"""Run one model against a fixed survey fixture on the project's llama.cpp image."""

import argparse
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from benchmark import DATA

IMAGE = "ghcr.io/ggml-org/llama.cpp@sha256:5b43086e3ba7ea5794d72904654f6cd41224a9b1c6ac0398f4940ee380d30f23"
HELPER = "python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b"
PROMPT = re.compile(r"prompt eval time\s*=\s*([\d.]+) ms /\s*(\d+) tokens")
DECODE = re.compile(
    r"\|\s+eval time\s*=\s*([\d.]+) ms /\s*(\d+) tokens.*?,\s*([\d.]+) tokens per second"
)


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, stderr=subprocess.STDOUT).strip()


def memory_samples(container, stop, samples):
    units = {"B": 1, "KiB": 2**10, "MiB": 2**20, "GiB": 2**30}
    while not stop.is_set():
        try:
            display = docker("stats", "--no-stream", "--format", "{{.MemUsage}}", container).split(" / ")[0]
        except subprocess.CalledProcessError:
            return
        match = re.fullmatch(r"([\d.]+)([A-Za-z]+)", display)
        if match and match[2] in units:
            samples.append(round(float(match[1]) * units[match[2]]))
        stop.wait(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Model source identifier and revision")
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--model-file", type=Path, required=True,
                        help="Host path, or a filename inside --model-volume")
    parser.add_argument("--model-volume", help="Existing read-only Docker model volume")
    parser.add_argument("--data-dir", type=Path, default=DATA / "evaluation")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    if args.output.exists():
        parser.error(f"results already exist at {args.output}")
    model_path = f"/models/{args.model_file.name}" if args.model_volume else "/models/model.gguf"
    mount = (
        f"type=volume,source={args.model_volume},target=/models,readonly"
        if args.model_volume else
        f"type=bind,source={args.model_file.resolve(strict=True)},target={model_path},readonly"
    )
    identity = docker(
        "run", "--rm", "--pull", "never", "--network", "none", "--mount", mount, HELPER,
        "python", "-c",
        "import hashlib,os,sys; p=sys.argv[1]; print(hashlib.file_digest(open(p,'rb'),'sha256').hexdigest(),os.path.getsize(p))",
        model_path,
    )
    checksum, size = identity.split()
    if checksum != args.sha256:
        parser.error(f"GGUF hash mismatch: {checksum}")
    docker_memory = int(docker("info", "--format", "{{.MemTotal}}"))
    container = docker(
        "run", "--detach", "--pull", "never", "--user", "1000:1000", "--read-only",
        "--tmpfs", "/tmp", "--cap-drop", "ALL", "--security-opt", "no-new-privileges=true",
        "--mount", mount, "--publish", "127.0.0.1::8080", IMAGE,
        "--model", model_path, "--alias", "survey-coder", "--reasoning", "off",
        "--host", "0.0.0.0", "--port", "8080", "--ctx-size", "4096", "--parallel", "1",
        "--threads", "4", "--threads-batch", "4",
    )
    partial = args.output.with_suffix(".partial.json")
    log_path = args.output.with_suffix(".server.log")
    samples = []
    stop = threading.Event()
    sampler = threading.Thread(target=memory_samples, args=(container, stop, samples), daemon=True)
    try:
        binding = docker("port", container, "8080/tcp")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(90):
            try:
                with opener.open(f"http://{binding}/health", timeout=2) as reply:
                    if reply.status == 200:
                        break
            except (OSError, urllib.error.URLError):
                if docker("inspect", "--format", "{{.State.Running}}", container) == "false":
                    raise RuntimeError(f"model server exited before readiness: {args.source}")
                time.sleep(2)
        else:
            raise TimeoutError(f"model server readiness timed out: {args.source}")
        print(f"Ready: {args.source}", flush=True)
        sampler.start()
        command = [
            sys.executable, "-B", str(Path(__file__).with_name("benchmark.py")),
            "--model", "survey-coder", "--model-sha256", checksum,
            "--runtime", "Docker Desktop ARM64 CPU, 4096 context, one slot, four threads, reasoning off",
            "--data-dir", str(args.data_dir), "--warmup", str(args.warmup),
            "--checkpoint", str(partial), "--output", str(partial),
        ]
        if args.limit is not None:
            command.extend(("--limit", str(args.limit)))
        subprocess.run(command, env={**os.environ, "LLAMA_BASE_URL": f"http://{binding}/v1"}, check=True)
    finally:
        stop.set()
        if sampler.ident is not None:
            sampler.join(timeout=10)
        try:
            log_path.write_text(docker("logs", container) + "\n")
        finally:
            docker("rm", "--force", container)

    result = json.loads(partial.read_text())
    logs = log_path.read_text()
    prompt = PROMPT.findall(logs)
    decode = DECODE.findall(logs)
    rows = result["rows"]
    expected = len(rows) + len(result["warmup_ids"])
    if result["partial"] or len(prompt) != expected or len(decode) != expected:
        raise RuntimeError(f"incomplete timing or case records: {len(prompt)} prompt, {len(decode)} decode, expected {expected}")
    for row, (prompt_ms, input_tokens), (decode_ms, output_tokens, rate) in zip(
        rows, prompt[-len(rows):], decode[-len(rows):], strict=True,
    ):
        row["server"] = {
            "prompt_tokens_processed": int(input_tokens), "prompt_elapsed_ms": float(prompt_ms),
            "output_tokens": int(output_tokens), "decode_elapsed_ms": float(decode_ms),
            "generation_tokens_per_second": float(rate),
        }
    if not samples:
        raise RuntimeError("Docker reported no usable memory samples")
    result.update(
        model_source=args.source, gguf_bytes=int(size), llama_image=IMAGE, docker_memory_bytes=docker_memory,
        ram_sample_count=len(samples), memory_highest_sample_gib=max(samples) / 2**30,
        generation_tokens_per_second_median=median(row["server"]["generation_tokens_per_second"] for row in rows),
    )
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(args.output)
    partial.unlink()
    print(f"Saved {args.output}", flush=True)


if __name__ == "__main__":
    main()
