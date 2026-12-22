#!/usr/bin/env bash
set -euo pipefail
cd /srv/wb-ai-assistant
idle=0
for attempt in $(seq 1 12); do
  jobs=$(timeout 8s docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U wb_assistant -d wb_assistant -Atc "SELECT DISTINCT kind FROM jobs WHERE status='running' ORDER BY kind;")
  if [[ -z "$jobs" ]]; then idle=1; break; fi
  printf 'BUSY %s: %s\n' "$attempt" "$(echo "$jobs" | paste -sd, -)"
  if [[ "$attempt" != 12 ]]; then sleep 10; fi
done
if [[ "$idle" != 1 ]]; then echo 'SKIPPED: no idle window; no model request made'; exit 0; fi
echo 'No running application jobs at check; sending one synthetic request.'
docker compose exec -T worker python -u - <<'PY'
import json, os, sys, time
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler, Request

base = "http://ollama:11434"
opener = build_opener(ProxyHandler({}))
model = os.environ.get("OLLAMA_MODEL", "").strip()
if not model:
    sys.exit("STOP: OLLAMA_MODEL is not set in the running worker.")

def get_json(path, body=None, timeout=5):
    payload = None if body is None else json.dumps(body).encode()
    return json.load(opener.open(Request(base + path, data=payload,
        headers={"Content-Type": "application/json"}), timeout=timeout))

def probe(phase, fn):
    start = time.monotonic()
    try:
        value = fn()
    except HTTPError as exc:
        sys.exit(f"{phase} HTTP_{exc.code} elapsed={time.monotonic()-start:.1f}s")
    except (TimeoutError, URLError, ValueError, KeyError) as exc:
        kind = type(exc.reason).__name__ if isinstance(exc, URLError) else type(exc).__name__
        sys.exit(f"{phase} {kind} elapsed={time.monotonic()-start:.1f}s")
    print(f"{phase} OK elapsed={time.monotonic()-start:.1f}s", flush=True)
    return value

def ask(prompt, context, verdict=False):
    data = {"model": model, "stream": False, "think": False,
        "messages": [{"role":"user", "content": prompt + "\n/no_think"}],
        "options": {"num_ctx": context, "num_predict": 96, "temperature": 0}}
    if verdict:
        data["format"] = {"type":"object","properties":{"compliant":{"type":"boolean"}},
            "required":["compliant"],"additionalProperties":False}
    result = get_json("/api/chat", data, timeout=120)
    for k in ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration"):
        if isinstance(result.get(k), int):
            print(f"{k[:-9]}={result[k] / 1e9:.2f}s", flush=True)
    for k in ("prompt_eval_count", "eval_count"):
        if isinstance(result.get(k), int):
            print(f"{k}={result[k]}", flush=True)
    value = result["message"]["content"].strip()
    if not value or result.get("done_reason") == "length":
        raise ValueError("incomplete")
    if verdict:
        value = json.loads(value)["compliant"]
        if type(value) is not bool:
            raise ValueError("invalid verdict")
    return value

tags = probe("TAGS", lambda: get_json("/api/tags"))
if model not in {x.get("name") for x in tags.get("models", [])}:
    sys.exit("STOP: configured model tag is not in the local list.")
print(f"MODEL {model}", flush=True)
reply = probe("DRAFT", lambda: ask("Это тест. Напиши короткий вежливый ответ на вымышленный отзыв: «У коробки помят угол. Сам товар цел». Не обещай возврат или компенсацию. Одно предложение.", 8192))
PY
