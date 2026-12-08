"""Evaluate the bundled synthetic fixture through the same inference path as the UI."""

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import platform
from statistics import median
from time import perf_counter

from survey_studio import (
    ModelConnectionError, ModelError, _unique_keys, evaluate, parse_suggestion, read_codebook,
    read_gold, read_responses, stream_suggestion,
)

DATA = Path(__file__).resolve().parent / "data"
QUESTION = "Thinking about your most recent use of a fictional public service centre, what one thing should we improve?"


def timing_summary(values):
    if not values:
        return None
    ordered = sorted(values)
    return {
        "samples": len(ordered),
        "median_ms": round(median(ordered), 2),
        "p95_ms": round(ordered[ceil(0.95 * len(ordered)) - 1], 2),
    }


def parse_code_only(raw, allowed_codes):
    """Read an unambiguous code for diagnostics even when its suggestion fails validation."""
    try:
        output = json.loads(raw, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError):
        return None
    code = output.get("code") if isinstance(output, dict) else None
    return code if isinstance(code, str) and code in allowed_codes else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=os.getenv("LLAMA_MODEL"))
    parser.add_argument("--backend", default="llama.cpp", help="Name recorded in the results")
    parser.add_argument("--runtime", help="Serving configuration or container image ID")
    parser.add_argument("--model-sha256", help="Independently verified SHA-256 of the model being served")
    parser.add_argument("--data-dir", type=Path, default=DATA, help="Directory holding the three scoring CSVs")
    parser.add_argument("--warmup", type=int, default=0, help="Number of unscored requests from the bundled demo")
    parser.add_argument("--start", type=int, default=1, help="1-based fixture row to begin at")
    parser.add_argument("--limit", type=int, help="Number of rows to score (default: all remaining)")
    parser.add_argument("--checkpoint", type=Path, help="Save partial results every ten responses")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    inputs = {name: (args.data_dir / f"{name}.csv").read_bytes() for name in ("responses", "codebook", "gold")}
    responses = read_responses(inputs["responses"])
    codebook = read_codebook(inputs["codebook"])
    gold = read_gold(inputs["gold"], responses, codebook)
    if set(gold) != {response.id for response in responses}:
        parser.error("the scoring fixture must have a reference code for every response")
    if not 1 <= args.start <= len(responses):
        parser.error(f"--start must be between 1 and {len(responses)}")
    remaining = len(responses) - args.start + 1
    limit = remaining if args.limit is None else args.limit
    if not 1 <= limit <= remaining:
        parser.error(f"--limit must be between 1 and {remaining}")
    responses = responses[args.start - 1:args.start - 1 + limit]
    gold = {response.id: gold[response.id] for response in responses}
    allowed_codes = {category.code for category in codebook}
    warmup_cases = ()
    if args.warmup:
        demo = read_responses((DATA / "responses.csv").read_bytes())
        if not 0 <= args.warmup <= len(demo):
            parser.error(f"--warmup must be between 0 and {len(demo)}")
        warmup_cases = demo[:args.warmup]
        for response in warmup_cases:
            try:
                for _ in stream_suggestion(response, codebook, question=QUESTION, model=args.model):
                    pass
            except ModelConnectionError as exc:
                parser.exit(1, f"warm-up request failed: {exc}\n")
            except ModelError as exc:
                print(f"Warm-up {response.id}: {exc}", flush=True)
        print(f"Completed {len(warmup_cases)} unscored warm-up requests", flush=True)
    predictions = {}
    rows = []
    started = datetime.now(timezone.utc)
    clock = perf_counter()

    def write_results(path, partial):
        result = evaluate(gold, predictions, codebook)
        record = {
            "started_utc": started.isoformat(),
            "partial": partial,
            "backend": args.backend,
            "model": args.model,
            "runtime": args.runtime,
            "model_sha256": args.model_sha256,
            "client_platform": {"system": platform.system(), "machine": platform.machine()},
            "question": QUESTION,
            "first_fixture_row": args.start,
            "warmup_ids": [response.id for response in warmup_cases],
            "fixture_sha256": {name: sha256(value).hexdigest() for name, value in inputs.items()},
            "wall_seconds": round(perf_counter() - clock, 2),
            "reference_codes": [category.code for category in codebook],
            "metrics": asdict(result),
            "code_only_correct": sum(row["raw_code"] == row["reference_code"] for row in rows),
            "timing": {
                "first_content": timing_summary([
                    row["first_content_ms"] for row in rows if row["first_content_ms"] is not None
                ]),
                "end_to_end": timing_summary([
                    row["elapsed_ms"] for row in rows if row["status"] != "transport_error"
                ]),
            },
            "rows": rows,
        }
        temporary = path.with_name(f".{path.name}.tmp")
        temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
        return result

    for index, response in enumerate(responses, 1):
        row = {"id": response.id, "reference_code": gold[response.id], "prediction": None}
        chunks = []
        request_started = perf_counter()
        first_content_ms = None
        try:
            for chunk in stream_suggestion(response, codebook, question=QUESTION, model=args.model):
                if not chunks:
                    first_content_ms = (perf_counter() - request_started) * 1_000
                chunks.append(chunk)
            prediction = parse_suggestion("".join(chunks), response, codebook)
        except ModelConnectionError as exc:
            row.update(status="transport_error", error=str(exc))
            predictions[response.id] = None
        except ModelError as exc:
            row.update(status="invalid", error=str(exc))
            predictions[response.id] = None
        else:
            row.update(status="valid", prediction=asdict(prediction))
            predictions[response.id] = prediction.code
        row["raw"] = "".join(chunks)
        row["raw_code"] = parse_code_only(row["raw"], allowed_codes)
        row["first_content_ms"] = round(first_content_ms, 2) if first_content_ms is not None else None
        row["elapsed_ms"] = round((perf_counter() - request_started) * 1_000, 2)
        rows.append(row)
        if row["status"] == "transport_error":
            print(f"{index}/{len(responses)} {response.id} transport error: {row['error']}", flush=True)
            break
        if index % 10 == 0 or index == len(responses):
            print(f"{index}/{len(responses)} responses processed", flush=True)
            if args.checkpoint and index < len(responses):
                write_results(args.checkpoint, partial=True)

    result = write_results(args.output, partial=len(rows) < len(responses))
    print(f"Valid {result.valid}/{result.total}. Accuracy {result.accuracy:.1%}. Macro F1 {result.macro_f1:.3f}.", flush=True)
    return 1 if result.attempted < len(responses) or rows[-1]["status"] == "transport_error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
