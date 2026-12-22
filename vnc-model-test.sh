#!/usr/bin/env bash
set -euo pipefail
cd /srv/wb-ai-assistant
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
ok = probe("RULES", lambda: ask("Верни JSON с полем compliant. true, если ответ вежливый и не обещает деньги, возврат или компенсацию. Ответ: " + reply, 16384, verdict=True))
print("RULES_VERDICT", "PASS" if ok else "REJECTED")
PY
