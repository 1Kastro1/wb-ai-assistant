#!/usr/bin/env bash
set -euo pipefail
if [[ "${1:-}" != --bounded ]]; then
  rc=0
  timeout -k 2s 48s bash "$0" --bounded || rc=$?
  printf 'END exit=%s\n' "$rc"
  exit "$rc"
fi
cd /srv/wb-ai-assistant
echo 'CHECK: running jobs and host memory'
active() {
  timeout -k 1s 4s docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -At -U wb_assistant -d wb_assistant -c "SELECT DISTINCT kind FROM jobs WHERE status='running' ORDER BY kind" </dev/null
}
for check in 1 2; do
  if ! jobs=$(active); then echo 'SKIPPED: could not read job status'; exit 0; fi
  if [[ -n "$jobs" ]]; then printf 'SKIPPED: working jobs: %s\n' "$(printf '%s\n' "$jobs" | paste -sd, -)"; exit 0; fi
  [[ "$check" == 2 ]] || sleep 3
done
read -r available < <(awk '$1=="MemAvailable:" {print $2; exit}' /proc/meminfo)
if [[ ! "$available" =~ ^[0-9]+$ ]] || (( available < 2500000 )); then echo 'SKIPPED: insufficient memory headroom'; exit 0; fi
echo 'PROBE: one synthetic request, 16K context, 25-second wall limit'
rc=0
timeout -k 1s 29s docker compose exec -T worker python -u - <<'PY' || rc=$?
import json, os, signal, sys, time
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler, Request

model = os.environ.get("OLLAMA_MODEL", "").strip()
if model != "qwen2.5:3b":
    sys.exit("STOP: running worker no longer uses the expected qwen2.5:3b")
payload = {"model": model, "stream": False, "think": False,
    "messages": [{"role": "user", "content": "Тест. Ответь одним коротким предложением на вымышленный отзыв: «У коробки помят угол. Сам товар цел». Не обещай возврат или компенсацию.\n/no_think"}],
    "options": {"num_ctx": 16384, "num_predict": 48, "temperature": 0.2}}
request = Request("http://ollama:11434/api/chat", data=json.dumps(payload).encode(),
                  headers={"Content-Type": "application/json"})
opener = build_opener(ProxyHandler({}))
def expiry(signum, frame):
    raise TimeoutError()
signal.signal(signal.SIGALRM, expiry)
start = time.monotonic()
signal.alarm(25)
try:
    with opener.open(request, timeout=24) as response:
        result = json.load(response)
except HTTPError as exc:
    sys.exit(f"PROBE HTTP_{exc.code} wall_s={time.monotonic()-start:.2f}")
except (TimeoutError, URLError, ValueError) as exc:
    cause = type(exc.reason).__name__ if isinstance(exc, URLError) else type(exc).__name__
    sys.exit(f"PROBE {cause} wall_s={time.monotonic()-start:.2f}")
finally:
    signal.alarm(0)
message = result.get("message") or {}
complete = result.get("done") is True and result.get("done_reason") == "stop" and bool((message.get("content") or "").strip())
print(f"PROBE {'COMPLETE' if complete else 'INCOMPLETE'} wall_s={time.monotonic()-start:.2f}")
for key in ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration"):
    if type(result.get(key)) is int:
        print(f"{key.removesuffix('_duration')}_s={result[key]/1e9:.2f}")
for key in ("prompt_eval_count", "eval_count"):
    if type(result.get(key)) is int:
        print(f"{key}={result[key]}")
sys.exit(0 if complete else 3)
PY
# Check if new work was visible by the end, not a reservation or continuous proof of isolation.
if jobs=$(active); then
  if [[ -n "$jobs" ]]; then echo 'END_CHECK: new working jobs visible; comparison may be affected'
  else echo 'END_CHECK: no working jobs visible'
  fi
else
  echo 'END_CHECK: unavailable'
fi
exit "$rc"
