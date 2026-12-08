# Docker setup

Start Docker Desktop or a Docker Engine with Compose. Run the commands from the repository root. Allow space for the container images and the 4.68 GB model download.

```sh
docker build -f production/Dockerfile.prod -t survey-coding-studio-prod:local .
docker build -f production/Dockerfile.proxy -t survey-coding-studio-proxy:local production
docker pull ghcr.io/ggml-org/llama.cpp@sha256:5b43086e3ba7ea5794d72904654f6cd41224a9b1c6ac0398f4940ee380d30f23
docker pull python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b
sh production/prepare-model.sh
docker compose -f production/docker-compose-prod.yaml up -d --wait --wait-timeout 180
```

Open `http://127.0.0.1:8501`, load the demo, and select **Stream a suggestion**. To code several answers, choose a batch size and select **Start background coding**. Use **Refresh queue** to see completed suggestions. Confirm or change their codes, then download the CSV from **Export**.

The model setup verifies the Qwen2.5-7B Instruct Q4_K_M checksum before copying the weights to the `survey-coding-studio-models` Docker volume. To reuse an existing copy of the exact model file, pass its path to `sh production/prepare-model.sh /path/to/model.gguf` in place of the download command.

```sh
sh production/smoke-test.sh
docker compose -f production/docker-compose-prod.yaml down
```

The `down` command leaves the model volume available for the next run. Start again with the same `up` command. To diagnose a startup failure, run `docker compose -f production/docker-compose-prod.yaml logs llama`.

## Development container

Build the development image, then pull the llama.cpp and helper images and prepare the model as above.

```sh
docker build -f development/Dockerfile.dev -t survey-coding-studio-dev:local .
```

In VS Code, choose **Dev Containers: Reopen in Container**. In the container terminal, run:

```sh
python -m streamlit run app.py --server.address=0.0.0.0 \
  --server.headless=true --browser.gatherUsageStats=false --server.maxUploadSize=5
```

VS Code forwards port 8501. Stop the production stack or pick a different forwarded local port if it is in use.

If you change `development/requirements.in`, regenerate the Python 3.12 lock with `uv`:

```sh
(cd development && uv pip compile requirements.in --universal --python-version 3.12 \
  --generate-hashes --only-binary=:all: --exclude-newer '3 days' -o requirements.txt)
```

Both Docker builds use hash-locked Python wheels and check dependencies with `pip-audit`. The production build compiles the Streamlit app and coding modules with Nuitka. To scan the built images with the supplied Trivy wrapper:

```sh
docker pull aquasec/trivy
sh production/scan-images.sh survey-coding-studio-dev:local \
  survey-coding-studio-prod:local survey-coding-studio-proxy:local
```
