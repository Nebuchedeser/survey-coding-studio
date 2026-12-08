# Survey Coding Studio

Survey Coding Studio helps research teams turn open-ended survey answers into categories they can count. A local language model proposes a code, an exact quote from the answer, and a short rationale. The reviewer can accept the suggestion, override it, or code the answer manually. The CSV export records the model suggestion and the reviewer’s final decision in separate columns.

![Survey Coding Studio review screen showing a suggested code, the source quote, and the reviewer controls](docs/review.png)

## Try it locally

Follow the [Docker quick start](production/README.md) to build the app and start the local model. The first run downloads a 4.68 GB model file. On the recorded deployment, the inference container reached about 5.8 GiB of RAM.

For a quick tour without downloading the model, use Python 3.12 from the repository root:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes --only-binary=:all: -r development/requirements.txt
python -m streamlit run app.py --server.address=127.0.0.1 --browser.gatherUsageStats=false --server.maxUploadSize=5
```

Open `http://127.0.0.1:8501` and select **Load the 100-response demo**. You can manually code responses, view the summary, and export a CSV immediately. Streaming suggestions, background coding, and codebook drafting use the local llama.cpp server from the Docker setup.

| Input CSV | Required columns |
| --- | --- |
| Responses | `id,text` |
| Codebook | `code,label,description` |
| Optional reference labels | `id,code` |

Use UTF-8 CSVs and supply the survey question in the app. IDs and codes are handled as text to preserve leading zeroes. Review decisions are stored for the browser session, so download your CSV before closing the session or loading a different dataset.

## Architecture

The Docker Compose stack runs Nginx, Streamlit, and llama.cpp. Only Nginx publishes a host port, bound to localhost. Streamlit sends the survey question, codebook, and one response at a time to llama.cpp over an internal network. Reference labels stay in the app for scoring. The app checks each proposed code against the codebook and verifies that the quote occurs verbatim in the response. A background worker processes batches while the reviewer continues coding.

## Model evaluation

Four CPU-served, 4-bit models were tested on the same 100 synthetic English responses with ten categories. Correct counts require a valid suggestion with the reference code. Invalid replies count as errors. Latency measures the full reply through validation across all 100 cases.

| Model | Correct / 100 | Valid / 100 | Macro F1 | Reply p50 / p95 |
| --- | ---: | ---: | ---: | ---: |
| Qwen3.5-2B | 73 | 93 | 0.740 | 5.13 s / 7.08 s |
| Qwen3.5-4B | 86 | 96 | 0.873 | 11.87 s / 16.12 s |
| Ministral 3 3B Instruct | 85 | 95 | 0.870 | 4.17 s / 8.52 s |
| **Qwen2.5-7B Instruct** | **89** | **97** | **0.904** | **7.66 s / 25.36 s** |

Qwen2.5-7B is the default because it returned the most correct, valid suggestions. Ministral was faster on this fixture. The benchmark labels were checked against the codebook before inference and have no independent annotation. These scores describe the synthetic fixture.

[Benchmark procedure and per-case results](results/evaluation-2026-12-01/) · [Evaluation fixture](data/evaluation/) · [Evaluation screen after 10 demo responses](docs/evaluation.png)

## Development

```sh
python -m unittest discover -s tests -v
```

The tests cover CSV validation, streamed output, manual review, background processing, and export. The [deployment guide](production/README.md) covers the Docker setup, its live smoke test, and the VS Code Dev Container. The two benchmark runners use the same CSV and suggestion validators as the UI.

Built by Nikitas Valtadoros for the AI Applications Development course at Deree. Codex assisted with development and review. Runtime dependencies, container images, and model weights are distributed under their respective licenses.
