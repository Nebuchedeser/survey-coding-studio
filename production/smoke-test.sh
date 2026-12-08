#!/bin/sh
set -eu

compose() {
    COMPOSE_FILE="${COMPOSE_FILE:-production/docker-compose-prod.yaml}" docker compose "$@"
}

address=$(compose port proxy 8080)
case "$address" in
    127.0.0.1:*) ;;
    *) echo "Expected a loopback proxy binding, got $address" >&2; exit 1 ;;
esac
curl --fail --silent --show-error --max-time 10 --retry 3 --retry-connrefused "http://$address/_stcore/health"
printf '\n'
compose exec -T app python - <<'PY'
import os
import time
import urllib.request
from pathlib import Path
from app import DEMO_QUESTION, main
from survey_studio import ModelConnectionError, ModelError, parse_suggestion, read_codebook, read_responses, stream_suggestion
from streamlit.testing.v1 import AppTest

assert os.geteuid() == 1000 and callable(main)
assert Path("/app").is_dir() and not os.access("/app", os.W_OK)
app_test = AppTest.from_file("/app/launcher.py", default_timeout=60).run()
assert not app_test.exception
next(button for button in app_test.button if button.label == "Load the 100-response demo").click().run()
assert not app_test.exception
assert any(metric.label == "Responses" and metric.value == "100" for metric in app_test.metric)
print("Compiled Streamlit launcher opened the 100-response demo.")

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for attempt in range(60):
    try:
        with opener.open("http://llama:8080/health", timeout=2) as reply:
            if reply.status == 200:
                break
    except OSError:
        if attempt == 59:
            raise
    time.sleep(2)
data = Path("/app/data")
codebook = read_codebook((data / "codebook.csv").read_bytes())
responses = read_responses((data / "responses.csv").read_bytes())
for response in responses[:5]:
    try:
        raw = "".join(stream_suggestion(response, codebook, question=DEMO_QUESTION))
        suggestion = parse_suggestion(raw, response, codebook)
    except ModelConnectionError:
        raise
    except ModelError as exc:
        print(f"Fixture response {response.id} was rejected: {exc}")
    else:
        print(f"The compiled backend streamed valid code {suggestion.code} for {response.id} through llama.cpp.")
        break
else:
    raise SystemExit("No valid suggestion in the five-response production smoke check.")
PY
