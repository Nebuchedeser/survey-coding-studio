# Four-model synthetic benchmark

The completed 100-case runs are available for [Qwen3.5-2B](qwen35-2b.json),
[Qwen3.5-4B](qwen35-4b.json), [Ministral 3 3B](ministral3-3b.json), and
[Qwen2.5-7B](qwen25-7b.json). The [production profile](production-profile.json)
records ten additional cases served through the compiled app client.

The [frozen fixture](../../data/evaluation/) contains 100 new synthetic responses.
Each model gets the same question, case order, codebook, and two unscored warm-up
requests from the demo. The benchmark uses the app's normal JSON request and
validation rules. An invalid reply counts as incorrect. The code-only diagnostic
also scores an unambiguous in-codebook label from a readable JSON reply that the
app rejected. Macro F1 averages the ten codebook categories.

Run each 4-bit GGUF using the same ARM64 CPU llama.cpp image and Docker Desktop
allocation, one model at a time. The server uses one slot, four inference threads,
four batch threads, a 4,096-token context and reasoning disabled. The models use
their embedded chat templates and the server's default cache behavior. Keep the
dedicated server free of other requests.

| Model | GGUF source | SHA-256 |
| --- | --- | --- |
| Qwen3.5-2B | [Unsloth revision](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/tree/f6d5376be1edb4d416d56da11e5397a961aca8ae) | `aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223` |
| Qwen3.5-4B | [Unsloth revision](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/tree/e87f176479d0855a907a41277aca2f8ee7a09523) | `00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4` |
| Ministral 3 3B Instruct | [Mistral revision](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512-GGUF/tree/eb599d408350ea2bb60452cb86be7c7b2fc28227) | `9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8` |
| Qwen2.5-7B Instruct | [Ollama qwen2.5:7b-instruct](https://ollama.com/library/qwen2.5:7b-instruct) model blob, served by llama.cpp | `2bada8a7450677000f678be90653b85d364de7db25eb5ea54136ada5f3933730` |

From the source root, ensure the pinned llama.cpp and Python helper images are
cached using the pulls in the [Docker quick start](../../production/README.md).
For each row, use the matching `Q4_K_M` file and checksum with the following
command. The runner independently checks the mounted file before starting.
For the Ollama weights, use the model blob whose SHA-256 matches the table.

```sh
python3 benchmark_docker.py \
  --source 'model source and revision' \
  --model-file /absolute/path/to/model.gguf \
  --sha256 MODEL_SHA256 \
  --output results/repeat-model-name.json
```

A model in a Docker volume can also be supplied by passing `--model-volume`
and using the volume-relative filename for `--model-file`. A run saves client
first-text and through-validation latency, raw replies and validation outcomes,
fixture hashes, server prompt tokens processed, generated tokens and decode
rate. The RAM value is the highest inference-container usage observed by
periodic Docker sampling after readiness. A partial checkpoint and server log
are retained if the runner cannot complete a model.
