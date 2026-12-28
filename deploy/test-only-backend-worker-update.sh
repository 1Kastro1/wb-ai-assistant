#!/usr/bin/env bash
# PINNED-HOLD V9: exact combined TEST-only code update. Exact signed main SHA/tree/sole parent independently confirmed by raw GitHub commit metadata on 2026-12-28. Exact final-main regression and secret CI passed; hard-disabled pending independent exact helper review.
# Preserve old strict REAL0 configuration and failed selection. No successor activation or publication,
# model download/deletion, policy edits, or automatic DB restore. Operator supplies private
# independently verified release/host pins in a root-owned 0600 inert manifest; never commit it.
# Normal app startup can update documented scheduler runtime metadata and queue state.
set -Eeuo pipefail
umask 077
export LC_ALL=C
stage=PRECHECK
phase=none
fail(){ echo "GUARD_STOP $stage" >&2; exit 1; }
# FINALIZATION IS A SEPARATE REVIEW TASK. These literal values are intentionally
# not accepted from the shell environment, a caller, or the private manifest.
readonly FINAL_MAIN_SHA='bd052fb1e26c05b3f2dc827874de7297f39cfa5e'
readonly FINAL_REVIEW_HEAD='53f35755a6a3b60adc26b902b079bfaf588c0dc8' # exact reviewed PR342 source head
readonly FINAL_REVIEW_REF='refs/pull/342/head'
readonly FINAL_MAIN_GRAPH='4f213d81a2432d36a9952fea5ae4aeee739366d4d629c284412b61b6ac0586b8' # verified exact single-parent signed squash graph
readonly FINAL_REVIEW_GRAPH='e4033005c6816acdbb70fae2a08d965ad5a1d825572933721eebd354ff153e33' # exact reviewed source-parent graph
readonly FINAL_COUNT_HEAD='1'
readonly FINAL_COUNT_TOTAL='1'
stage=FINAL_PINS_REQUIRED
[[ $FINAL_MAIN_SHA =~ ^[a-f0-9]{40}$ && $FINAL_REVIEW_HEAD =~ ^[a-f0-9]{40}$ &&
   $FINAL_REVIEW_REF =~ ^refs/pull/[0-9]+/head$ &&
   $FINAL_MAIN_GRAPH =~ ^[a-f0-9]{64}$ && $FINAL_REVIEW_GRAPH =~ ^[a-f0-9]{64}$ &&
   $FINAL_COUNT_HEAD =~ ^[1-9][0-9]*$ && $FINAL_COUNT_TOTAL =~ ^[1-9][0-9]*$ ]] || fail
# Final gate requires independent verification of the signed raw main commit,
# exact tree and parents, all final main CI, and review of the final helper.
# Remaining HOLD literals may only be changed in a separately reviewed artifact.
readonly FINAL_MAIN_SIGNATURE='VERIFIED_bd052fb1e26c05b3f2dc827874de7297f39cfa5e_e32b9ad28ccf03d393f7960caa08004958a9737c' # raw GitHub verification true/valid, same signed payload
readonly FINAL_MAIN_CI='GREEN_bd052fb1e26c05b3f2dc827874de7297f39cfa5e_52220444295_52220444329' # exact signed-main regression and secret success
readonly FINAL_HELPER_QA='GO_EXACT_FINAL_HELPER_SOURCE_REVIEWED'
stage=FINAL_CI_REVIEW_REQUIRED
[[ $FINAL_MAIN_SIGNATURE = 'VERIFIED_bd052fb1e26c05b3f2dc827874de7297f39cfa5e_e32b9ad28ccf03d393f7960caa08004958a9737c' &&
   $FINAL_MAIN_CI = 'GREEN_bd052fb1e26c05b3f2dc827874de7297f39cfa5e_52220444295_52220444329' &&
   $FINAL_HELPER_QA = 'GO_EXACT_FINAL_HELPER_SOURCE_REVIEWED' ]] || fail
stage=PRECHECK
[[ $EUID = 0 ]] || fail
mode=apply
if [[ $# = 2 && $1 = --pins ]];then mode=pins
else
 [[ $# = 8 && $1 = --apply-test-update-quiet-authorized ]] || fail
 tuplepin=$3 configpin=$4 envpin=$5 statepin=$6 modelpin=$7 manifestpin=$8
 for p in "$tuplepin" "$configpin" "$envpin" "$statepin" "$modelpin" "$manifestpin"; do [[ $p =~ ^[a-f0-9]{64}$ ]] || fail; done
fi
[[ $mode != pins ]] || trap 'echo "GUARD_STOP $stage" >&2' ERR
stage=PRE01_MANIFEST
# Strictly parse data, never source, eval or print it. Absolute private paths must
# be canonical and administrator-controlled; the manifest is not a trusted script.
manifest=$(python3 -I - "$2" "$FINAL_MAIN_SHA" "$FINAL_REVIEW_HEAD" "$FINAL_COUNT_HEAD" "$FINAL_COUNT_TOTAL" 2>/dev/null <<'PY_MANIFEST'
import os,re,sys,stat,datetime,pathlib,hashlib
p=sys.argv[1]
fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW)
with os.fdopen(fd,"rb") as f:
 st=os.fstat(f.fileno());assert st.st_uid==0 and stat.S_ISREG(st.st_mode) and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o600
 data=f.read(16385);assert len(data)<=16384
assert data.endswith(b"\n") and b"\r" not in data and b"\0" not in data
keys="old oldtree review_head new tree diffpin old_backend_source_pin backend_source_pin old_frontend_source_pin frontend_source_pin model model_digest supervisor oldbranch newbranch oldlast repo_dir backup_root update_lock secret_file containerd_root data_volume backend_image frontend_image cpu_quota cpu_period primary_threads model_family model_size count_head count_total".split()
v={}
for line in data.decode("ascii").splitlines():
 k,sep,x=line.partition("=");assert sep and k in keys and k not in v and x and not any(c.isspace() for c in x)
 v[k]=x
assert set(v)==set(keys)
for k in "old oldtree review_head new tree".split():assert re.fullmatch(r"[a-f0-9]{40}",v[k])
for k in "diffpin old_backend_source_pin backend_source_pin old_frontend_source_pin frontend_source_pin model_digest".split():assert re.fullmatch(r"[a-f0-9]{64}",v[k])
assert len({v[k] for k in ("old","review_head","new")})==3
assert v["old"]=="f2589b00b51ed6df0e5141cc04b6f36c55dc9aa8"
assert v["oldtree"]=="75ae37d3c5423884c1e3b4a66d1840996a5ec378"
assert v["review_head"]==sys.argv[3]
assert v["new"]==sys.argv[2]
assert v["tree"]=="e32b9ad28ccf03d393f7960caa08004958a9737c"
assert v["old_backend_source_pin"]=="559c7727c85c0c5071f9ca1e5b291f1e0924d40914b4d52dda5c925c88de88ed"
assert v["backend_source_pin"]=="15f32beb7d71ef72c700cbbfcdf5314ac44a37871c7d95f5502c598acc05fa02"
assert v["old_frontend_source_pin"]=="6ddefc4ed6d3c6d5c29b4427939c15265aa7e41fcede2b7e28e27b961faca7db"
assert v["frontend_source_pin"]=="98714f35ed97b1027962f46f25a557da55f2a5d9bc7d284455a30fa4ae45fe5e"
assert (v["count_head"],v["count_total"])==(sys.argv[4],sys.argv[5])
assert v["old_frontend_source_pin"]!=v["frontend_source_pin"]
assert v["diffpin"]=="38ea686b455ed0c6f4f066a9705ada49654f75599feab7945c6dafd1af48663e"
for k in ("model","supervisor"):assert re.fullmatch(r"[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*",v[k]) and "cloud" not in v[k].casefold()
assert v["model"]==v["supervisor"]=="qwen3:1.7b"
assert v["model_digest"]=="8f68893c685c3ddff2aa3fffce2aa60a30bb2da65ca488b61fff134a4d1730e7"
assert not re.search(r"(?:^|/)qwen2\.5:3b",v["model"])
for k in ("oldbranch","newbranch"):assert re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/-]*",v[k]) and ".." not in v[k]
assert v["oldbranch"]!=v["newbranch"] and v["newbranch"]!="main"
dt=datetime.datetime.fromisoformat(v["oldlast"]);assert dt.utcoffset()==datetime.timedelta(0)
for k in ("repo_dir","backup_root","secret_file","containerd_root"):
 x=pathlib.Path(v[k]);assert x.is_absolute() and x.resolve(strict=True)==x and x!=pathlib.Path("/") and re.fullmatch(r"/[A-Za-z0-9._/-]+",v[k])
# Linux standard /var/lock -> /run/lock is the only noncanonical lock directory
# alias we accept. Never accept a symlink at the lock file itself or arbitrary
# aliases. Preserve the manifest's original path for the pinned backup binding.
lock=pathlib.Path(v["update_lock"])
assert lock.is_absolute() and lock!=pathlib.Path("/") and re.fullmatch(r"/[A-Za-z0-9._/-]+",v["update_lock"])
resolved=lock.resolve(strict=True)
if resolved!=lock:
 assert lock.parent==pathlib.Path("/var/lock") and resolved==pathlib.Path("/run/lock")/lock.name
 alias=lock.parent.lstat()
 assert stat.S_ISLNK(alias.st_mode) and alias.st_uid==0
 assert os.readlink(lock.parent) in ("/run/lock","../run/lock")
 target=pathlib.Path("/run/lock").lstat()
 assert stat.S_ISDIR(target.st_mode) and target.st_uid==0 and target.st_mode&stat.S_ISVTX
 for p in (pathlib.Path("/var"),pathlib.Path("/run")):
  meta=p.lstat()
  assert stat.S_ISDIR(meta.st_mode) and meta.st_uid==0 and not meta.st_mode&0o022
assert lock.parent.resolve(strict=True)==resolved.parent
for directory in (resolved.parent,*resolved.parent.parents):
 d=directory.lstat()
 assert stat.S_ISDIR(d.st_mode) and d.st_uid==0
 assert not d.st_mode&0o022 or d.st_mode&stat.S_ISVTX
meta=lock.lstat()
actual=resolved.lstat()
assert stat.S_ISREG(meta.st_mode) and stat.S_ISREG(actual.st_mode)
assert meta.st_uid==0 and actual.st_uid==0 and meta.st_nlink==actual.st_nlink==1
assert not meta.st_mode&0o022 and not actual.st_mode&0o022
assert (meta.st_dev,meta.st_ino)==(actual.st_dev,actual.st_ino)
lock_identity=f"{meta.st_dev}:{meta.st_ino}"
for k in ("data_volume","backend_image","frontend_image"):assert re.fullmatch(r"[a-z0-9][a-z0-9._-]*",v[k])
assert v["backend_image"]!=v["frontend_image"]
for k in ("model_family","model_size"):assert re.fullmatch(r"[a-z0-9][a-z0-9._-]*",v[k])
for k in ("cpu_quota","cpu_period","primary_threads","count_head","count_total"):
 assert re.fullmatch(r"[1-9][0-9]{0,8}",v[k])
assert 1<=int(v["primary_threads"])<=16 and int(v["primary_threads"])<=-(-int(v["cpu_quota"])//int(v["cpu_period"]))
for k in keys:print(v[k])
print(hashlib.sha256(data).hexdigest())
print(lock_identity)
PY_MANIFEST
) || fail
mapfile -t pin_values <<< "$manifest"
unset manifest
pin_keys=(old oldtree review_head new tree diffpin old_backend_source_pin backend_source_pin old_frontend_source_pin frontend_source_pin model model_digest supervisor oldbranch newbranch oldlast repo_dir backup_root update_lock secret_file containerd_root data_volume backend_image frontend_image cpu_quota cpu_period primary_threads model_family model_size count_head count_total manifest_sha lock_identity)
[[ ${#pin_values[@]} = ${#pin_keys[@]} ]] || fail
for i in "${!pin_keys[@]}";do printf -v "${pin_keys[i]}" '%s' "${pin_values[i]}";done
unset pin_values pin_keys i
[[ $manifest_sha =~ ^[a-f0-9]{64}$ && $lock_identity =~ ^[0-9]+:[0-9]+$ ]] || fail
[[ $mode = pins || "$manifest_sha" = "$manifestpin" ]] || fail
stage=PRE02_REF_FORMAT
git check-ref-format --branch "$oldbranch" >/dev/null 2>&1 || fail
git check-ref-format --branch "$newbranch" >/dev/null 2>&1 || fail
stage=PRE03_INHERITED_ENV
for key in PYTHONOPTIMIZE PYTHONHOME PYTHONPATH PYTHONUSERBASE PYTHONSTARTUP PYTHONINSPECT BASH_ENV ENV DOCKER_HOST DOCKER_CONTEXT COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_ENV_FILES GIT_DIR GIT_WORK_TREE GIT_CONFIG GIT_CONFIG_GLOBAL GIT_CONFIG_SYSTEM GIT_CONFIG_COUNT GIT_SSH GIT_SSH_COMMAND WB_OLLAMA_PRIMARY_THREADS OLLAMA_MODEL OLLAMA_SUPERVISOR_MODEL WB_RELEASE_SHA WB_ENABLE_REAL_PUBLISH WB_LIVE_CANARY_ONLY WB_LIVE_CANARY_RELEASE_SINCE WB_LIVE_CANARY_MODEL_ATTESTATION WB_OZON_TEST_CANDIDATE_ONLY WB_OZON_TEST_CANDIDATE_SINCE WB_OZON_TEST_CANDIDATE_MODELS WB_OZON_TEST_APPROVAL_ONLY WB_OZON_ONE_SHOT_EXECUTION WB_CANARY_SUCCESSOR_ATTESTATION_SHA256 WB_CANARY_SUCCESSOR_TREE; do [[ ! -v $key ]] || fail; done
# Reconstruct the verified *existing* strict triple only. New release SHA is
# the sole changed app environment value; no new cutoff or successor pin.
export WB_LIVE_CANARY_ONLY=I_EXPLICITLY_AUTHORIZE_SINGLE_LIVE_CANARY
export WB_LIVE_CANARY_RELEASE_SINCE=2026-12-27T18:16:18+00:00
export WB_LIVE_CANARY_MODEL_ATTESTATION=$(printf '{"qwen3:1.7b":{"digest":"%s","license":"Apache-2.0"}}' "$model_digest")
readonly WB_LIVE_CANARY_ONLY WB_LIVE_CANARY_RELEASE_SINCE WB_LIVE_CANARY_MODEL_ATTESTATION
readonly OLD_CONFIG_PIN=2d4bd2594ee1de067f8b9f2d4ae713a3083eb1b85afdbff6ce69603de1e204b6
stage=PRE04_REPOSITORY
cd "$repo_dir"
[[ "$(git rev-parse --show-toplevel)" = "$repo_dir" ]] || fail
stage=PRE05_ORIGIN
origin_raw=$(git config --get remote.origin.url) || fail
origin_resolved=$(git remote get-url origin) || fail
[[ "$origin_raw" = "$origin_resolved" ]] || fail
case "$origin_raw" in
 https://github.com/1Kastro1/wb-ai-assistant|https://github.com/1Kastro1/wb-ai-assistant.git|git@github.com:1Kastro1/wb-ai-assistant.git|ssh://git@github.com/1Kastro1/wb-ai-assistant.git) ;;
 *) fail;;
esac
unset origin_raw origin_resolved
stage=PRE06_UPDATE_LOCK
[[ -f "$update_lock" && ! -L "$update_lock" && "$(stat -Lc '%d:%i' "$update_lock")" = "$lock_identity" ]] || fail
exec 8<"$update_lock"
[[ "$(stat -Lc '%d:%i' /proc/self/fd/8)" = "$lock_identity" ]] || fail
flock -n 8 || fail
[[ -f "$update_lock" && ! -L "$update_lock" && "$(stat -Lc '%d:%i' "$update_lock")" = "$lock_identity" ]] || fail
dc(){ docker compose -f docker-compose.yml --env-file .env "$@"; }
sha(){ sha256sum | cut -d' ' -f1; }
tuple(){ local s c attested; attested=$(secret_metadata) || return 1; printf 'update-lock %s\nsecret-attestation %s\n' "$lock_identity" "$attested"; for s in backend worker postgres frontend ollama ollama-complaints; do
 c=$(dc ps -q "$s" 2>/dev/null); [[ $c =~ ^[a-f0-9]{64}$ ]]||return 1
 docker inspect --format "$s {{.Id}} {{.Image}} {{.State.StartedAt}}" "$c" 2>/dev/null || return 1
 done; }
untouched(){ local s c; for s in postgres ollama ollama-complaints;do
 c=$(dc ps -q "$s" 2>/dev/null); [[ $c =~ ^[a-f0-9]{64}$ ]] || return 1
 docker inspect --format "$s {{.Id}} {{.Image}} {{.State.StartedAt}}" "$c" 2>/dev/null || return 1
 done; }
envsha(){ sha256sum .env | cut -d' ' -f1; }
# All on-disk optional phase/canary keys stay blank; strict triple is reconstructed above from verified old runtime. No file edits.
canary_env_file_blank(){
 python3 -I -c 'import pathlib,re
b=pathlib.Path(".env").read_bytes()
assert b.endswith(b"\n") and b"\r" not in b and b"\0" not in b
for key in (b"WB_LIVE_CANARY_ONLY",b"WB_LIVE_CANARY_RELEASE_SINCE",b"WB_LIVE_CANARY_MODEL_ATTESTATION",b"WB_OZON_TEST_CANDIDATE_ONLY",b"WB_OZON_TEST_CANDIDATE_SINCE",b"WB_OZON_TEST_CANDIDATE_MODELS",b"WB_OZON_TEST_APPROVAL_ONLY",b"WB_OZON_ONE_SHOT_EXECUTION",b"WB_CANARY_SUCCESSOR_ATTESTATION_SHA256",b"WB_CANARY_SUCCESSOR_TREE"):
 lines=[x for x in b.splitlines(keepends=True) if re.match(rb"^\s*(?:export\s+)?"+key+rb"(?:[^A-Za-z0-9_]|$)",x)]
 assert lines in ([],[key+b"=\n"])
' >/dev/null 2>&1
}
config_normal(){
 python3 -I -c 'import json,sys,hashlib
x=json.load(sys.stdin)
for s in ("backend","worker"):
 e=x["services"][s]["environment"]; e.pop("WB_RELEASE_SHA",None)
 for key in ("WB_OZON_ONE_SHOT_EXECUTION","WB_CANARY_SUCCESSOR_ATTESTATION_SHA256","WB_CANARY_SUCCESSOR_TREE"):
  assert not e.get(key)
 for key in ("WB_OZON_TEST_CANDIDATE_ONLY","WB_OZON_TEST_CANDIDATE_SINCE","WB_OZON_TEST_CANDIDATE_MODELS","WB_OZON_TEST_APPROVAL_ONLY"):
  assert key in e and e[key]==""
print(hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest())'
}
cfg(){ WB_RELEASE_SHA="$1" dc config --format json 2>/dev/null; }
cfgraw(){ cfg "$1"|sha; }
config_safe(){
 python3 -I -c 'import json,sys,os
x=json.load(sys.stdin)
for s in ("backend","worker"):
 e=x["services"][s]["environment"]
 assert e.get("WB_RELEASE_SHA")==sys.argv[1]
 assert e.get("WB_OLLAMA_PRIMARY_THREADS")==sys.argv[2]
 assert e.get("OLLAMA_MODEL")==sys.argv[3] and e.get("OLLAMA_SUPERVISOR_MODEL")==sys.argv[4]
 assert e.get("WB_ENABLE_REAL_PUBLISH")=="0"
 for key in ("WB_LIVE_CANARY_ONLY","WB_LIVE_CANARY_RELEASE_SINCE","WB_LIVE_CANARY_MODEL_ATTESTATION"):
  assert key in e and e[key]==os.environ[key] and e[key]
 for key in ("WB_OZON_ONE_SHOT_EXECUTION","WB_CANARY_SUCCESSOR_ATTESTATION_SHA256","WB_CANARY_SUCCESSOR_TREE"):
  assert not e.get(key)
 for key in ("WB_OZON_TEST_CANDIDATE_ONLY","WB_OZON_TEST_CANDIDATE_SINCE","WB_OZON_TEST_CANDIDATE_MODELS","WB_OZON_TEST_APPROVAL_ONLY"):
  assert key in e and e[key]==""
' "$1" "$primary_threads" "$model" "$supervisor" "$([[ $1 = "$old" ]] && echo old || echo new)" >/dev/null 2>&1
}
psq(){ dc exec -T postgres psql -X -qAt -v ON_ERROR_STOP=1 -U wb_assistant -d wb_assistant -c "BEGIN READ ONLY; SET LOCAL statement_timeout='5s'; $1; ROLLBACK;" 2>/dev/null; }
# Only the two exact no-send and immutable-history SELECTs below use the bounded scan timeout.
# All other SQL guards keep the original 5s timeout; no retry or fallback on errors.
psq_history_guard(){ dc exec -T postgres psql -X -qAt -v ON_ERROR_STOP=1 -U wb_assistant -d wb_assistant -c "BEGIN READ ONLY; SET LOCAL statement_timeout='60s'; $1; ROLLBACK;" 2>/dev/null; }
archive_idle(){ [[ "$(psq "SELECT count(*) FROM jobs WHERE kind='drafts' AND status IN ('queued','running') AND NOT cancel_requested AND COALESCE(NULLIF(result::jsonb->'archive','null'::jsonb),'false'::jsonb) IS DISTINCT FROM 'false'::jsonb")" = 0 ]]; }
flag_state(){ psq "SELECT count(*)::text||':'||coalesce(max(value::text),'') FROM app_settings WHERE key='editorial_action_cards_enabled'"; }
phase_unused(){
 local mount path
 [[ "$(docker volume inspect -f '{{.Driver}}' "$data_volume")" = local ]] || return 1
 mount=$(docker volume inspect -f '{{.Mountpoint}}' "$data_volume") || return 1
 [[ -d "$mount" && -r "$mount" && -x "$mount" ]] || return 1
 path="$mount/ozon-candidate-provenance-v1"
 [[ ! -e "$path" && ! -L "$path" ]] || return 1
 path="$mount/live-canary-successor-v2"
 [[ ! -e "$path" && ! -L "$path" ]] || return 1
 [[ "$(psq "SELECT count(*) FROM app_settings WHERE key LIKE 'ozon-candidate-provenance%' OR key LIKE 'ozon-one-shot-%' OR key LIKE 'live-canary-successor-%'")" = 0 ]]
}
safetystate(){
 phase_unused || return 1
 [[ $mode != pins ]] || stage=PIN01B_TRIAL_FLAG
 [[ "$(flag_state)" = 1:false ]] || return 1
 [[ $mode != pins ]] || stage=PIN01C_TEST_MODE
 [[ "$(psq "SELECT value::text FROM app_settings WHERE key='test_mode'")" = true ]] || return 1
 [[ $mode != pins ]] || stage=PIN01D_SCHEDULE
 local expected_flags='{"publication_enabled":false,"publication_markets":{"wb":false,"ozon":false,"yandex":false},"drafts_all_history":false}'
 [[ "$(psq "SELECT (jsonb_build_object('publication_enabled',value::jsonb->'publication_enabled','publication_markets',value::jsonb->'publication_markets','drafts_all_history',value::jsonb->'drafts_all_history')='$expected_flags'::jsonb) FROM app_settings WHERE key='automation_schedule'")" = t ]] || return 1
 [[ $mode != pins ]] || stage=PIN01E_CANARY
 [[ "$(psq "SELECT count(*) FROM app_settings WHERE key ILIKE '%canary%' AND key<>'live-canary-preparation-v1'")" = 0 ]] || return 1
 failedpin >/dev/null && no_send_since_cutoff || return 1
 [[ $mode != pins ]] || stage=PIN01F_LAST_PUBLICATION
 [[ "$(psq "SELECT max(confirmed_at) FROM publication_jobs")" = "$oldlast" ]] || return 1
 [[ $mode != pins ]] || stage=PIN01G_ARCHIVE_QUEUE
 archive_idle || return 1
}
# Internal SHA256 of the entire selected terminal failed preparation and
# complete job/review/draft rows, including ordinary quality and review body.
# Only the digest is emitted; no private record or exception is displayed.
failedpin(){
 local q x
 q=$(cat <<'SQL_FAILED'
SELECT encode(sha256(convert_to(jsonb_build_array(s.value::jsonb,to_jsonb(j),
 to_jsonb(r),to_jsonb(d))::text,'UTF8')),'hex')
FROM app_settings s
JOIN jobs j ON j.id=s.value#>>'{claim,job_id}'
JOIN reviews r ON r.id=s.value#>>'{claim,review_id}'
JOIN generated_answers d ON d.review_id=r.id
WHERE s.key='live-canary-preparation-v1'
AND jsonb_typeof(s.value::jsonb)='object'
AND s.value::jsonb-ARRAY['claim','config','completed']='{}'::jsonb
AND s.value->>'config'='2d4bd2594ee1de067f8b9f2d4ae713a3083eb1b85afdbff6ce69603de1e204b6'
AND s.value::jsonb->'completed'='[]'::jsonb
AND j.kind='single_draft' AND j.status IN ('completed','failed','cancelled')
AND j.max_attempts=1 AND j.attempts BETWEEN 0 AND 1
AND j.result::jsonb->'pending_canary'=s.value::jsonb->'claim'
AND j.result::jsonb->'selected_ids'=jsonb_build_array(r.id)
AND (j.result->>'finished_at') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+]00:00)$'
AND (j.result->>'finished_at')::timestamptz BETWEEN '2026-12-27 18:16:18+00' AND now()
AND r.marketplace='wb' AND r.rating=3 AND r.is_answered IS FALSE
AND r.risk='NORMAL' AND r.manual IS FALSE AND r.safety_critical IS FALSE
AND r.status IS NOT NULL AND r.existing_answer='' AND r.wb_account_id=s.value#>>'{claim,store_id}'
AND r.product_id=s.value#>>'{claim,product_id}'
AND r.created_at=s.value#>>'{claim,created_at}' AND r.received_at=s.value#>>'{claim,received_at}'
AND d.revision=1 AND d.original=d.text AND d.edits::jsonb='[]'::jsonb
AND d.model='qwen3:1.7b' AND jsonb_typeof(d.quality)='object'
AND NOT d.quality ? 'live_canary_pending_source_v1' AND NOT d.quality ? 'live_canary_source_v1'
AND NOT EXISTS(SELECT 1 FROM publication_jobs p WHERE p.review_id=r.id)
SQL_FAILED
)
 x=$(psq "$q") || return 1
 [[ $x =~ ^[a-f0-9]{64}$ ]] || return 1
 printf '%s' "$x"
}
no_send_since_cutoff(){
 local q x
 q=$(cat <<'SQL_NO_SEND'
SELECT
 NOT EXISTS(SELECT 1 FROM actions WHERE kind IS NULL OR payload::jsonb ? 'live_canary'
   OR (kind LIKE '%publish%' AND (jsonb_typeof(payload::jsonb) IS DISTINCT FROM 'object'
   OR created_at IS NULL OR created_at !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+]00:00)$' OR created_at::timestamptz>='2026-12-27 18:16:18+00')))
 AND NOT EXISTS(SELECT 1 FROM publication_jobs p LEFT JOIN actions a ON a.id=p.action_id
   WHERE a.id IS NULL OR a.kind IS DISTINCT FROM 'publish' OR a.created_at IS NULL
   OR a.created_at !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+]00:00)$'
   OR a.created_at::timestamptz>='2026-12-27 18:16:18+00'
   OR p.status IS NULL OR p.status NOT IN ('published','simulated','rejected','cancelled','retryable')
   OR p.confirmed_at IS NULL OR (p.status='published' AND p.confirmed_at='')
   OR (p.confirmed_at<>'' AND p.confirmed_at !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+]00:00)$')
   OR nullif(p.confirmed_at,'')::timestamptz>='2026-12-27 18:16:18+00')
 AND NOT EXISTS(SELECT 1 FROM app_settings WHERE key LIKE 'publication-attempt:%'
   AND (jsonb_typeof(value::jsonb) IS DISTINCT FROM 'object' OR value::jsonb ? 'live_canary'
   OR (value->>'attempted_at') IS NULL OR (value->>'attempted_at') !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+]00:00)$'
   OR (value->>'attempted_at')::timestamptz>='2026-12-27 18:16:18+00'))
 AND NOT EXISTS(SELECT 1 FROM network_audit WHERE operation IN ('publish','question_publish')
   AND (status IS NULL OR timestamp IS NULL OR timestamp !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+]00:00)$' OR
   (status IS DISTINCT FROM 'BLOCKED' AND timestamp::timestamptz>='2026-12-27 18:16:18+00')))
 AND NOT EXISTS(SELECT 1 FROM user_activity WHERE method='POST' AND path LIKE '/settings/live-canary/%'
   AND path<>'/settings/live-canary/prepare' AND (timestamp IS NULL OR timestamp !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+]00:00)$'
   OR timestamp::timestamptz>='2026-12-27 18:16:18+00'))
SQL_NO_SEND
)
 x=$(psq_history_guard "$q") || return 1
 [[ $x = t ]]
}
historypin(){
 local q x
 q=$(cat <<'SQL_HISTORY'
SELECT encode(sha256(convert_to(jsonb_build_array(
(SELECT coalesce(string_agg(encode(sha256(convert_to(to_jsonb(a)::text,'UTF8')),'hex'),'' ORDER BY a.id),'')
 FROM actions a WHERE kind LIKE '%publish%' OR payload::jsonb ? 'live_canary'),
(SELECT coalesce(string_agg(encode(sha256(convert_to(to_jsonb(p)::text,'UTF8')),'hex'),'' ORDER BY p.id),'')
 FROM publication_jobs p),
(SELECT coalesce(string_agg(encode(sha256(convert_to(to_jsonb(s)::text,'UTF8')),'hex'),'' ORDER BY s.key),'')
 FROM app_settings s WHERE key LIKE 'publication-attempt:%'))::text,'UTF8')),'hex')
SQL_HISTORY
)
 x=$(psq_history_guard "$q") || return 1
 [[ $x =~ ^[a-f0-9]{64}$ ]] || return 1
 printf '%s' "$x"
}
pubpin(){ local x; x=$(psq "SELECT count(*)::text||':'||coalesce(max(confirmed_at),'')||':'||md5(coalesce(string_agg(md5(id||':'||status||':'||confirmed_at),'' ORDER BY id),'')) FROM publication_jobs WHERE confirmed_at<>''") || return 1
 [[ -n "$x" ]] || return 1
 printf '%s' "$x"|sha; }
schema(){ psq "SELECT version_num FROM alembic_version ORDER BY version_num"; }
raw_settingspin(){
 local x; x=$(psq "SELECT md5(coalesce(string_agg(key||':'||md5(value::text),'' ORDER BY key),'')) FROM app_settings WHERE key IN ('test_mode','automation_schedule','assistant_enabled','editorial_action_cards_enabled') OR key ILIKE '%canary%'") || return 1
 [[ $x =~ ^[a-f0-9]{32}$ ]] || return 1; printf '%s' "$x"|sha
}
# Exact policy pin, not a byte-equality claim for scheduler runtime metadata.
# main.lifespan/queue_scheduled_jobs may add event cutoff, per-store last_*,
# and scheduler_maintenance may write last_database_check outside the flock.
# Only these closed keys with known connected store IDs and well-typed values
# are excluded. All other settings and keys remain hashed, including publication
# and archive controls. Require existing canonical normalized schedule before
# startup; if default normalization would mutate other policy keys, HOLD.
schedule_policy(){
 psq "SELECT json_build_object('settings',coalesce(json_object_agg(key,value),'{}'::json),'stores',(SELECT coalesce(json_agg(s.id ORDER BY s.id),'[]'::json) FROM store_profiles s JOIN wb_accounts a ON a.id=s.id)) FROM app_settings WHERE key IN ('test_mode','automation_schedule','assistant_enabled','editorial_action_cards_enabled') OR key ILIKE '%canary%'" | python3 -I -c '
import hashlib,json,math,sys
from datetime import datetime
x=json.load(sys.stdin); settings=x["settings"]; raw=settings["automation_schedule"]
assert isinstance(raw,dict) and isinstance(x["stores"],list)
defaults={"enabled":False,"reviews_hours":3,"questions_hours":3,"products_hours":24,"backup_hours":24,
"drafts_enabled":False,"question_drafts_enabled":False,"drafts_hours":6,"auto_propose":False,"drafts_all_history":False,
"min_quality":96,"max_proposals":100,"drafts_days":7,"autonomous_reviews":False,"publication_low_ratings":False,
"publication_all_low_ratings":False,"publication_enabled":False,"publication_hours":1,"publication_reviews":True,"publication_questions":True}
value={**defaults,**raw}
markets=raw.get("publication_markets")
value["publication_markets"]={p:bool(markets.get(p,True)) if isinstance(markets,dict) else True for p in ("wb","ozon","yandex")}
for kind in ("reviews","questions"):
 value[kind+"_hours"]=int(raw.get(kind+"_hours",raw.get("sync_hours",3)))
 value[kind+"_sync_enabled"]=bool(raw.get(kind+"_sync_enabled",raw.get("sync_enabled",value["enabled"])))
value["question_drafts_hours"]=int(raw.get("question_drafts_hours",value["drafts_hours"]))
value["sync_hours"]=int(value.get("sync_hours",value["reviews_hours"]))
value["sync_enabled"]=value["reviews_sync_enabled"] or value["questions_sync_enabled"]
value["generation_enabled"]=bool(value["drafts_enabled"] or value["question_drafts_enabled"]) and bool(value["enabled"])
canon=lambda v:json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False)
assert canon(value)==canon(raw), "schedule normalization would change existing policy"
assert all(type(raw[k]) is type(v) for k,v in defaults.items())
assert raw["drafts_all_history"] is False
assert raw["publication_enabled"] is False and raw["publication_markets"]=={"wb":False,"ozon":False,"yandex":False}
assert all(type(x) is bool for x in raw["publication_markets"].values())
assert settings["test_mode"] is True
if "assistant_enabled" in settings: assert isinstance(settings["assistant_enabled"],bool)
stores=set(x["stores"]); assert all(isinstance(k,str) and k for k in stores)
allowed_numeric={"last_database_check"}|{f"last_{kind}:{sid}" for sid in stores for kind in ("products","reviews","questions","question_drafts")}
allowed_receipt={f"review_event_received_since:{sid}" for sid in stores}
policy=dict(raw)
for k in allowed_numeric & policy.keys():
 v=policy.pop(k); assert type(v) in (float,int) and math.isfinite(v) and v>=0
for k in allowed_receipt & policy.keys():
 v=policy.pop(k); assert isinstance(v,str) and datetime.fromisoformat(v).tzinfo is not None
settings["automation_schedule"]=policy
print(hashlib.sha256(canon({"settings":settings,"stores":sorted(stores)}).encode()).hexdigest())
' 2>/dev/null
}
settingspin(){ local x p z f h; x=$(schedule_policy) || return 1; p=$(pubpin) || return 1; z=$(schema) || return 1; f=$(failedpin) || return 1; h=$(historypin) || return 1; [[ $x =~ ^[a-f0-9]{64}$ && $p =~ ^[a-f0-9]{64}$ && $f =~ ^[a-f0-9]{64}$ && $h =~ ^[a-f0-9]{64}$ && -n "$z" ]] || return 1; printf '%s\n' "$x" "$p" "$z" "$f" "$h"|sha; }
idle(){
 [[ "$(psq "SELECT count(*) FROM generation_claims WHERE expires_at>extract(epoch FROM now())")" = 0 ]] &&
 [[ "$(psq "SELECT count(*) FROM jobs WHERE status='running'")" = 0 ]]
}
sourcecode='import pathlib,hashlib,sys
root=pathlib.Path(sys.argv[1])
h=hashlib.sha256()
for p in sorted(root.rglob("*"),key=lambda p:p.relative_to(root).as_posix()):
 if "__pycache__" in p.parts: continue
 assert not p.is_symlink()
 if p.is_file():
  h.update(p.relative_to(root).as_posix().encode());h.update(b"\0");h.update(hashlib.sha256(p.read_bytes()).digest())
print(h.hexdigest())'
hostsource(){ python3 -I -c "$sourcecode" "${1:-backend/app}" 2>/dev/null; }
gitsource(){ python3 -I -c 'import subprocess,hashlib,sys
root=sys.argv[2].encode()+b"/"
entries=subprocess.check_output(["git","ls-tree","-rz",sys.argv[1],sys.argv[2]]).split(b"\0")
h=hashlib.sha256()
for v in sorted((v for v in entries if v),key=lambda v:v.split(b"\t",1)[1]):
 meta,path=v.split(b"\t",1); mode,kind,oid=meta.split()
 assert mode in (b"100644",b"100755") and kind==b"blob" and path.startswith(root)
 h.update(path[len(root):]);h.update(b"\0");h.update(hashlib.sha256(subprocess.check_output(["git","cat-file","blob",oid.decode()])).digest())
print(h.hexdigest())
' "$1" "${2:-backend/app}" 2>/dev/null; }
secret_metadata(){ 
 [[ -f "$secret_file" && ! -L "$secret_file" && "$(stat -c '%u:%g:%a:%h' "$secret_file")" = '10001:10001:400:1' ]] || return 1
 { stat -c '%u:%g:%a:%h' "$secret_file"; sha256sum "$secret_file"; } | sha
}
secret_path(){
 cfg "$1"|python3 -I -c 'import json,sys
x=json.load(sys.stdin);assert x["secrets"]["wb_key"]["file"]==sys.argv[1]
' "$secret_file" >/dev/null 2>&1
}
# The exact pinned Dockerfile uses nonroot assistant UID 10001, with a
# file-backed compose secret. Host owner-read-only is least privilege. Verify
# identical underlying file and read-only mount for both app containers; never
# chmod/chown, print the key, or follow a replaced/symlinked key.
secret_container(){
 local cid=$1 mount expected observed
 secret_metadata >/dev/null || return 1
 mount=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/run/secrets/wb_key"}}{{.Type}}:{{.Source}}:{{.RW}}{{end}}{{end}}' "$cid" 2>/dev/null) || return 1
 [[ "$mount" = "bind:$secret_file:false" ]] || return 1
 expected=$(stat -Lc '%u:%g:%a:%h:%d:%i' "$secret_file") || return 1
 observed=$(docker exec "$cid" python -I -c '
import os,stat
p="/run/secrets/wb_key"
assert os.geteuid()==10001 and os.getegid()==10001 and os.environ.get("WB_SECRET_KEY_FILE")==p
s=os.lstat(p)
assert stat.S_ISREG(s.st_mode) and s.st_uid==s.st_gid==10001 and stat.S_IMODE(s.st_mode)==0o400 and s.st_nlink==1
assert os.access(p,os.R_OK) and not os.access(p,os.W_OK)
print(f"{s.st_uid}:{s.st_gid}:{stat.S_IMODE(s.st_mode):o}:{s.st_nlink}:{s.st_dev}:{s.st_ino}")
' 2>/dev/null) || return 1
 [[ "$observed" = "$expected" ]]
}
containersource(){ docker exec "$1" python -I -c "$sourcecode" /app/app 2>/dev/null; }
imagesource(){ docker run --rm --network none --read-only --entrypoint python "$1" -I -c "$sourcecode" /app/app 2>/dev/null; }
frontcode='const fs=require("fs"),p=require("path"),c=require("crypto"),root=process.argv[1],files=[];
function walk(d){for(const name of fs.readdirSync(p.join(root,d))){const rel=p.posix.join(d,name),f=p.join(root,rel),s=fs.lstatSync(f);if(s.isSymbolicLink())throw Error("symlink");if(s.isDirectory())walk(rel);else if(s.isFile())files.push(rel);else throw Error("nonregular");}}
walk("");const h=c.createHash("sha256");for(const rel of files.sort()){h.update(rel,"utf8");h.update(Buffer.from([0]));h.update(c.createHash("sha256").update(fs.readFileSync(p.join(root,rel))).digest());}console.log(h.digest("hex"));'
buildcode='const fs=require("fs"),c=require("crypto"),b=fs.readFileSync("/app/.next/BUILD_ID");if(!b.length)throw Error("missing build ID");console.log(c.createHash("sha256").update(b).digest("hex"));'
frontsource(){ docker exec "$1" node -e "$frontcode" /app/app 2>/dev/null; }
frontbuild(){ docker exec "$1" node -e "$buildcode" 2>/dev/null; }
imagefrontsource(){ docker run --rm --network none --read-only --entrypoint node "$1" -e "$frontcode" /app/app 2>/dev/null; }
imagefrontbuild(){ docker run --rm --network none --read-only --entrypoint node "$1" -e "$buildcode" 2>/dev/null; }
frontsvc(){ local c
 c=$(dc ps -q frontend 2>/dev/null) || return 1
 [[ -n "$c" && "$(docker inspect -f '{{.State.Running}}' "$c")" = true && "$(docker inspect -f '{{.Image}}' "$c")" = "$1" ]] &&
 [[ "$(frontsource "$c")" = "$2" && "$(frontbuild "$c")" = "$3" ]]
}
sourceclean(){
 [[ -z "$(git status --porcelain --untracked-files=no)" ]] &&
 [[ -z "$(git ls-files --others --exclude-standard backend frontend deploy docs)" ]] &&
 [[ -z "$(git ls-files --stage -- backend frontend deploy docs | awk '$1=="120000"||$1=="160000"')" ]]
}
runtime_env(){
 local s=$1 cid=$2 rev=$3
 cfg "$rev"|python3 -I -c 'import json,sys,subprocess
service,cid=sys.argv[1:];expected=json.load(sys.stdin)["services"][service]["environment"]
meta=json.loads(subprocess.check_output(["docker","inspect",cid]))[0]
actual={}
for line in meta["Config"]["Env"]:
 k,sep,v=line.partition("=");assert sep and k not in actual;actual[k]=v
assert all(k in actual and actual[k]==v for k,v in expected.items())
assert meta["Config"]["Labels"]["com.docker.compose.service"]==service
assert {m["Destination"] for m in meta["Mounts"]}=={"/data","/run/secrets/wb_key"}
assert len(meta["Mounts"])==2
for m in meta["Mounts"]:
 assert (m["Type"]=="volume" and m["RW"] is True) if m["Destination"]=="/data" else (m["Type"]=="bind" and m["RW"] is False)
' "$s" "$cid" >/dev/null 2>&1
}
svc(){
 local s=$1 image=$2 rev=$3 cid
 cid=$(dc ps -q "$s" 2>/dev/null) || return 1
 [[ -n "$cid" && "$(docker inspect -f '{{.Image}}' "$cid")" = "$image" ]] || return 1
 [[ "$(docker inspect -f '{{.State.Health.Status}}' "$cid")" = healthy ]] || return 1
 runtime_env "$s" "$cid" "$rev" || return 1
 [[ "$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$cid")" = "$data_volume" ]] || return 1
 docker exec -e PGOPTIONS='-c default_transaction_read_only=on -c statement_timeout=5000' "$cid" python -I -c 'import json,os,sys,pathlib
assert not any(k in os.environ for k in ("PYTHONOPTIMIZE","PYTHONHOME","PYTHONPATH","PYTHONUSERBASE","PYTHONSTARTUP","PYTHONINSPECT"))
pid1={}
for line in pathlib.Path("/proc/1/environ").read_bytes().split(b"\0"):
 if not line:continue
 k,sep,v=line.partition(b"=");assert sep and k not in pid1;pid1[k]=v
expected={"WB_RELEASE_SHA":sys.argv[1],"WB_OLLAMA_PRIMARY_THREADS":sys.argv[2],"OLLAMA_MODEL":sys.argv[3],
"OLLAMA_SUPERVISOR_MODEL":sys.argv[4],"WB_ENABLE_REAL_PUBLISH":"0",
"WB_LIVE_CANARY_ONLY":sys.argv[5],"WB_LIVE_CANARY_RELEASE_SINCE":sys.argv[6],"WB_LIVE_CANARY_MODEL_ATTESTATION":sys.argv[7]}
for k,v in expected.items():assert os.environ.get(k)==v and pid1.get(k.encode())==v.encode()
for k in ("WB_OZON_TEST_CANDIDATE_ONLY","WB_OZON_TEST_CANDIDATE_SINCE","WB_OZON_TEST_CANDIDATE_MODELS","WB_OZON_TEST_APPROVAL_ONLY","WB_OZON_ONE_SHOT_EXECUTION","WB_CANARY_SUCCESSOR_ATTESTATION_SHA256","WB_CANARY_SUCCESSOR_TREE"):
 assert not os.environ.get(k) and not pid1.get(k.encode())
assert not os.path.lexists("/run/secrets/wb_canary_successor_attestation")
sys.path.insert(0,"/app")
from app.config import REAL_PUBLISH
from app import live_canary,ozon_candidate_provenance,ozon_one_shot_proof,pending_canary
from app.db import Session
assert REAL_PUBLISH is False
assert ozon_candidate_provenance.config() is None and not ozon_one_shot_proof.opted_in()
cfg=live_canary.config();assert cfg and cfg["release"]==sys.argv[1] and cfg["cutoff"]==sys.argv[6] and cfg["models"]==json.loads(sys.argv[7])
assert cfg["primary"]=="qwen3:1.7b"
with Session() as db:
 assert pending_canary.prep_mode(db,cfg)
 selection=pending_canary.selected(db,cfg)
 if sys.argv[8]=="old":assert isinstance(selection,dict) and selection["config"]==sys.argv[9]
 else:assert selection=={}
' "$rev" "$primary_threads" "$model" "$supervisor" "$WB_LIVE_CANARY_ONLY" "$WB_LIVE_CANARY_RELEASE_SINCE" "$WB_LIVE_CANARY_MODEL_ATTESTATION" "$([[ $rev = "$old" ]] && echo old || echo new)" "$OLD_CONFIG_PIN" >/dev/null 2>&1 && secret_container "$cid"
}

router(){
 dc exec -T -e PGOPTIONS='-c default_transaction_read_only=on -c statement_timeout=5000' "$1" python -I -c 'import sys
sys.path.insert(0,"/app")
from app.config import OLLAMA_PRIMARY_THREADS
from app.model_router import ModelRouter
assert OLLAMA_PRIMARY_THREADS==int(sys.argv[2])
r=ModelRouter()
for task in ("FAST","STANDARD","OWNER_RULES"):
 x=r.choose(task); assert x["model"]==sys.argv[1]; assert x["options"]["num_thread"]==int(sys.argv[2]) and x["options"]["num_ctx"]==16384
assert r.choose("OWNER_RULES")["options"]["num_predict"]==512
assert not r.supervisor_available()
try: r.choose("REPLY_SUPERVISOR")
except ValueError: pass
else: raise AssertionError("independent supervisor unexpectedly enabled")
' "$model" "$primary_threads" >/dev/null 2>&1
}
same_db(){ safetystate && [[ "$(pubpin)" = "$publication" && "$(schema)" = "$schemapin" && "$(flag_state)" = "$flagpin" && "$(settingspin)" = "$statepin" ]]; }
health(){ python3 -I deploy/check_release_health.py --expected-release "$1" >/dev/null 2>&1; }
waitsvc(){ local s=$1 n; for n in {1..90};do
 local c; c=$(dc ps -q "$s" 2>/dev/null) || return 1
 if [[ -n $c && "$(docker inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null)" = healthy ]];then return 0;fi
 sleep 2
 done; return 1; }
recreate(){ WB_RELEASE_SHA="$1" dc up -d --no-deps --no-build --pull never --force-recreate "$2" >/dev/null 2>&1 && waitsvc "$2"; }
recreatefront(){ WB_RELEASE_SHA="$1" dc up -d --no-deps --no-build --pull never --force-recreate frontend >/dev/null 2>&1; }
restore_source(){
 [[ "$(git symbolic-ref --short HEAD)" = "$newbranch" || "$(git symbolic-ref --short HEAD)" = "$oldbranch" ]] || return 1
 sourceclean || return 1
 [[ "$(envsha)" = "$envpin" ]] || return 1
 git switch "$oldbranch" >/dev/null 2>&1 &&
 [[ "$(git rev-parse HEAD)" = "$old" && "$(git rev-parse HEAD^{tree})" = "$oldtree" ]] &&
 [[ "$(docker image inspect -f '{{.Id}}' "$rollbacktag")" = "$oldimage" ]] &&
 docker image tag "$rollbacktag" "$backend_image" >/dev/null 2>&1 &&
 [[ "$(docker image inspect -f '{{.Id}}' "$frontrollbacktag")" = "$oldfrontimage" ]] &&
 docker image tag "$frontrollbacktag" "$frontend_image" >/dev/null 2>&1
}
# Local model metadata only. No chat/generate/pull/delete; never print license/model lists.
model_attest(){
 local cid
 cid=$(dc ps -q backend 2>/dev/null) || return 1
 [[ -n "$cid" ]] || return 1
 docker exec "$cid" python -I -c '
import hashlib,json,sys,urllib.request
tag,digest,family,size=sys.argv[1:]
out=[]
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,req,fp,code,msg,headers,newurl): raise ValueError("metadata redirect refused")
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
for host in ("ollama","ollama-complaints"):
 base="http://"+host+":11434"
 def request(path,payload=None):
  data=None if payload is None else json.dumps(payload).encode()
  req=urllib.request.Request(base+path,data=data,headers={"Content-Type":"application/json"})
  with opener.open(req,timeout=10) as response:
   assert response.status==200
   return json.load(response)
 entries=[m for m in request("/api/tags").get("models",[]) if m.get("name")==tag and m.get("model",tag)==tag]
 assert len(entries)==1 and entries[0]["digest"].removeprefix("sha256:")==digest
 assert not any(entries[0].get(k) for k in ("remote_host","remote_model"))
 # /api/show is installed-model metadata, not generation or download.
 shown=request("/api/show",{"model":tag})
 assert not any(shown.get(k) for k in ("remote_host","remote_model"))
 license=shown.get("license",""); assert isinstance(license,str)
 normalized=" ".join(license.casefold().split())
 assert "apache license" in normalized and "version 2.0" in normalized
 details=shown.get("details",{})
 assert str(details.get("family","")).casefold()==family
 assert str(details.get("parameter_size","")).casefold()==size
 out.append([host,tag,digest,hashlib.sha256(license.encode()).hexdigest()])
assert len(out)==2
print(hashlib.sha256(json.dumps(out,separators=(",",":")).encode()).hexdigest())
' "$model" "$model_digest" "$model_family" "$model_size" 2>/dev/null
}
# Natural scheduled drain on the existing shared lock inode. Manual API/chat bypass
# it: explicit quiet owner/cooperator window remains a prerequisite.
maintenance_lock(){
 local mount path inode s cid actual
 [[ "$(docker volume inspect -f '{{.Driver}}' "$data_volume")" = local ]] || return 1
 mount=$(docker volume inspect -f '{{.Mountpoint}}' "$data_volume")
 [[ -d "$mount" ]] || return 1
 path="$mount/lock-maintenance"
 [[ -f "$path" && ! -L "$path" ]] || return 1
 inode=$(stat -Lc '%d:%i' "$path")
 for s in backend worker;do
  cid=$(dc ps -q "$s"); [[ -n "$cid" ]] || return 1
  actual=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}:{{.Source}}:{{.RW}}{{end}}{{end}}' "$cid")
  [[ "$actual" = "$data_volume:$mount:true" ]] || return 1
  [[ "$(docker exec "$cid" stat -Lc '%d:%i' /data/lock-maintenance)" = "$inode" ]] || return 1
  docker exec "$cid" python -I -c 'import os;assert os.environ.get("WB_DATA_DIR")=="/data"' >/dev/null 2>&1 || return 1
 done
 exec 7<"$path" || return 1
 flock -x -w 600 7 || return 1
 [[ "$(stat -Lc '%d:%i' /proc/self/fd/7)" = "$inode" && "$(stat -Lc '%d:%i' "$path")" = "$inode" ]] || return 1
 idle && archive_idle
}
unlock_maintenance(){
 if [[ -e /proc/self/fd/7 ]];then flock -u 7 || true; exec 7<&-;fi
}
# Only API/worker/frontend are replaced. All stateful/model
# containers remain in place. Old baseline is already disarmed and lawful;
# a rollback may restart ONLY that exact verified baseline, never a different model.
app_stopped(){
 local s c
 for s in backend worker frontend;do
  c=$(dc ps --all -q "$s" 2>/dev/null) || return 1
  if [[ -n "$c" ]];then [[ "$(docker inspect -f '{{.State.Running}}' "$c")" = false ]] || return 1;fi
 done
}
safe_unchanged(){
 [[ "$(envsha)" = "$envpin" && "$(untouched|sha)" = "$otherpin" && "$(secret_metadata)" = "$secretpin" ]] &&
 same_db
}
old_runtime(){
 svc backend "$oldimage" "$old" && svc worker "$oldimage" "$old" &&
 [[ "$(containersource "$(dc ps -q backend)")" = "$old_backend_source_pin" &&
    "$(containersource "$(dc ps -q worker)")" = "$old_backend_source_pin" ]] &&
 router backend && router worker && [[ "$(model_attest)" = "$modelpin" ]] &&
 frontsvc "$oldfrontimage" "$old_frontend_source_pin" "$oldfrontbuild" && health "$old"
}
rollback(){
 local rc=$?; trap - EXIT INT TERM
 trap unlock_maintenance EXIT
 [[ $rc != 0 ]] || return 0
 if [[ $phase = none ]];then echo "GUARD_STOP $stage";exit "$rc";fi
 echo "ROLLBACK_BEGIN $stage"
 if [[ $phase = source ]];then
  # Build failed before stop. The original running containers have not been
  # replaced. Restore only source/tag; do not interrupt them.
  [[ "$(tuple|sha)" = "$tuplepin" ]] || { echo ROLLBACK_HOLD_ORIGINAL_RUNTIME_CHANGED;exit "$rc"; }
  restore_source || { echo ROLLBACK_FAILED_SOURCE;exit "$rc"; }
  if safe_unchanged && [[ "$(cfgraw "$old")" = "$configpin" ]] && old_runtime;then
   echo "ROLLBACK_ORIGINAL_RUNTIME_PRESERVED $old"
  else echo ROLLBACK_HOLD_ORIGINAL_RUNTIME_VERIFY;fi
  exit "$rc"
 fi
 # After stop/replacement, no force: wait for a separately authorized
 # recovery if any claim/job is active. Never cancel or mutate queue records.
 if ! app_stopped;then
  idle || { echo ROLLBACK_HOLD_BUSY;exit "$rc"; }
  dc stop -t 90 worker >/dev/null 2>&1 && idle && dc stop -t 90 backend >/dev/null 2>&1 && dc stop -t 90 frontend >/dev/null 2>&1 && app_stopped || { echo ROLLBACK_HOLD_STOP;exit "$rc"; }
 fi
 restore_source || { echo ROLLBACK_FAILED_SOURCE;exit "$rc"; }
 if ! (app_stopped && idle && safe_unchanged && [[ "$(cfgraw "$old")" = "$configpin" && "$(gitsource "$old")" = "$old_backend_source_pin" &&
       "$(imagesource "$oldimage")" = "$old_backend_source_pin" &&
        "$(gitsource "$old" frontend/app)" = "$old_frontend_source_pin" &&
        "$(imagefrontsource "$oldfrontimage")" = "$old_frontend_source_pin" &&
        "$(imagefrontbuild "$oldfrontimage")" = "$oldfrontbuild" ]] && cfg "$old"|config_safe "$old");then
  echo ROLLBACK_ARTIFACTS_RESTORED_APP_STOPPED_NOT_SAFE_TO_RESTART;exit "$rc"
 fi
 # The pinned old image uses the identical lawful local model and all
 # disarmed values; state/schema/config must still match before starting.
 if recreate "$old" backend && recreate "$old" worker && recreatefront "$old" && safe_unchanged && old_runtime;then
  echo "ROLLBACK_SAFE_BASELINE_RESTORED $old"
 else
  if idle;then dc stop -t 90 worker >/dev/null 2>&1 && idle && dc stop -t 90 backend >/dev/null 2>&1 && dc stop -t 90 frontend >/dev/null 2>&1 && app_stopped || true;fi
  echo ROLLBACK_HOLD_BASELINE_HEALTH;
 fi
 exit "$rc"
}
# The existing pinned prepare-only backup implementation uses repository-defined
# deployment locations. Bind its exact declared paths/volume to the private
# manifest before invoking it; never run it for a different installation.
backup_binding(){
 python3 -I - "$repo_dir" "$backup_root" "$update_lock" "$secret_file" "$data_volume" <<'PY_BIND' >/dev/null 2>&1
import pathlib,sys
repo,backup,lock,secret,volume=sys.argv[1:]
lines=pathlib.Path("deploy/backup-vps.sh").read_text().splitlines()
assert lines.count("backup_dir="+backup)==1
assert lines.count("compose_file="+repo+"/docker-compose.yml")==1
assert lines.count("compose_env="+repo+"/.env")==1
assert lines.count("  exec 8>"+lock)==1
assert lines.count("data_mount=$(docker volume inspect -f '{{ .Mountpoint }}' "+volume+")")==1
p=pathlib.Path(secret)
assert lines.count('tar -czf "$config_tmp" -C '+str(p.parent)+' '+p.name+' '+chr(92))==1
assert lines.count('  -C '+repo+' .env')==1
PY_BIND
}


if [[ $mode = pins ]];then
 stage=PIN01_SOURCE
 [[ "$(git symbolic-ref --short HEAD)" = "$oldbranch" && "$(git rev-parse HEAD)" = "$old" && "$(git rev-parse HEAD^{tree})" = "$oldtree" ]] && sourceclean && safetystate || fail
 stage=PIN02_ENV_FILE
 [[ "$(stat -c '%u:%a:%h:%F' .env)" = '0:600:1:regular file' && ! -L .env && -z "$(git ls-files -- .env)" ]] || fail
 stage=PIN03_SECRET_METADATA
 secret_path "$old" && secret_metadata >/dev/null && canary_env_file_blank || fail
 stage=PIN04_COMPOSE
 cfg "$old"|config_safe "$old" || fail
 stage=PIN05_SOURCE_ARTIFACTS
 [[ "$(hostsource)" = "$old_backend_source_pin" && "$(gitsource "$old")" = "$old_backend_source_pin" &&
    "$(hostsource frontend/app)" = "$old_frontend_source_pin" && "$(gitsource "$old" frontend/app)" = "$old_frontend_source_pin" ]] || fail
 stage=PIN06_RUNTIME_ENV
 expected_image=$(docker image inspect -f '{{.Id}}' "$backend_image") || fail
 for s in backend worker;do
  c=$(dc ps -q "$s"); [[ -n "$c" ]] || fail
  im=$(docker inspect -f '{{.Image}}' "$c") || fail
  [[ "$im" = "$expected_image" ]] && svc "$s" "$im" "$old" || fail
  [[ "$(containersource "$c")" = "$old_backend_source_pin" ]] || fail
 done
 stage=PIN06B_FRONTEND
 front=$(dc ps -q frontend); [[ -n "$front" ]] || fail
 front_image=$(docker inspect -f '{{.Image}}' "$front") || fail
 front_build=$(frontbuild "$front") || fail
 [[ "$(docker image inspect -f '{{.Id}}' "$frontend_image")" = "$front_image" && "$front_build" =~ ^[0-9a-f]{64}$ ]] && frontsvc "$front_image" "$old_frontend_source_pin" "$front_build" || fail
 stage=PIN07_TUPLE
 t=$(tuple|sha) || fail
 stage=PIN08_CONFIG
 c=$(cfgraw "$old") || fail
 stage=PIN09_ENV_HASH
 e=$(envsha) || fail
 stage=PIN10_STATE
 d=$(settingspin) || fail
 stage=PIN11_MODEL
 m=$(model_attest) || fail
 router backend && router worker || fail
 stage=PIN12_HEALTH
 health "$old" || fail
 stage=PIN13_VALIDATE_HASHES
 for p in "$t" "$c" "$e" "$d" "$m";do [[ $p =~ ^[0-9a-f]{64}$ ]] || fail;done
 printf 'manifest_pin=%s\ntuple_pin=%s\nconfig_pin=%s\nenv_pin=%s\nstate_pin=%s\nmodel_pin=%s\n' "$manifest_sha" "$t" "$c" "$e" "$d" "$m"
 exit 0
fi
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
stage=MAINTENANCE_DRAIN
maintenance_lock || fail
stage=PRECHECK
[[ "$(git symbolic-ref --short HEAD)" = "$oldbranch" && "$(git rev-parse HEAD)" = "$old" && "$(git rev-parse HEAD^{tree})" = "$oldtree" ]] && sourceclean || fail
[[ "$(stat -c '%u:%a:%h:%F' .env)" = '0:600:1:regular file' && ! -L .env && -z "$(git ls-files -- .env)" && "$(envsha)" = "$envpin" ]] && canary_env_file_blank || fail
[[ "$(tuple|sha)" = "$tuplepin" && "$(cfgraw "$old")" = "$configpin" ]] || fail
otherpin=$(untouched|sha)
secret_path "$old" || fail
secretpin=$(secret_metadata)
normalpin=$(cfg "$old"|config_normal)
oldbackend=$(dc ps -q backend); oldworker=$(dc ps -q worker)
oldimage=$(docker inspect -f '{{.Image}}' "$oldbackend")
oldfront=$(dc ps -q frontend); oldfrontimage=$(docker inspect -f '{{.Image}}' "$oldfront"); oldfrontbuild=$(frontbuild "$oldfront")
[[ "$(docker image inspect -f '{{.Id}}' "$backend_image")" = "$oldimage" ]] || fail
[[ "$(docker image inspect -f '{{.Id}}' "$frontend_image")" = "$oldfrontimage" ]] || fail
[[ "$(hostsource)" = "$old_backend_source_pin" && "$(gitsource "$old")" = "$old_backend_source_pin" &&
   "$(hostsource frontend/app)" = "$old_frontend_source_pin" && "$(gitsource "$old" frontend/app)" = "$old_frontend_source_pin" ]] || fail
frontsvc "$oldfrontimage" "$old_frontend_source_pin" "$oldfrontbuild" && cfg "$old"|config_safe "$old" || fail
[[ "$(settingspin)" = "$statepin" ]] && safetystate && old_runtime || fail
publication=$(pubpin); schemapin=$(schema); flagpin=$(flag_state); raw_before=$(raw_settingspin)
[[ "$schemapin" = 0022 && "$publication" =~ ^[a-f0-9]{64}$ && "$flagpin" = 1:false && "$raw_before" =~ ^[a-f0-9]{64}$ && "$oldfrontbuild" =~ ^[a-f0-9]{64}$ ]] || fail
[[ "$(dc exec -T ollama cat /sys/fs/cgroup/cpu.max 2>/dev/null)" = "$cpu_quota $cpu_period" ]] || fail
disk_ok(){ local path free
 for path in "$repo_dir" "$backup_root" "$(docker info --format '{{.DockerRootDir}}')";do
  free=$(df -Pk "$path" | awk 'END{print $4}') || return 1
  [[ $free =~ ^[0-9]+$ ]] && ((free>=20*1024*1024)) || return 1
 done
 if [[ -n "$containerd_root" ]];then
  [[ -d "$containerd_root" ]] || return 1
  free=$(df -Pk "$containerd_root"|awk 'END{print $4}') || return 1
  [[ $free =~ ^[0-9]+$ ]] && ((free>=20*1024*1024)) || return 1
 fi
}
disk_ok || fail
stage=FETCH
git fetch --no-tags origin main >/dev/null 2>&1 || fail
[[ "$(git rev-parse origin/main)" = "$new" && "$(git rev-parse "$new^{tree}")" = "$tree" ]] || fail
# The final exact review ref/head, main SHA and graph hashes are literals
# finalized only after independent exact combined CI and user approval.
git fetch --no-tags origin "$FINAL_REVIEW_REF" >/dev/null 2>&1 || fail
[[ "$(git rev-parse FETCH_HEAD)" = "$review_head" && "$(git rev-parse "$review_head^{tree}")" = "$tree" ]] || fail
git merge-base --is-ancestor "$old" "$new" && git merge-base --is-ancestor "$old" "$review_head" || fail
[[ "$(git rev-list --topo-order --parents "$old..$new"|sha)" = "$FINAL_MAIN_GRAPH" &&
   "$(git rev-list --topo-order --parents "$old..$review_head"|sha)" = "$FINAL_REVIEW_GRAPH" ]] || fail
[[ "$(git rev-parse "$old:backend/migrations")" = 91f8c69ce81d152fd360bd83b3d158629f5ed001 && "$(git rev-parse "$new:backend/migrations")" = 91f8c69ce81d152fd360bd83b3d158629f5ed001 && "$(git rev-parse "$old:deploy")" = 7963f5e4a2072b3acf4495a6b7aa7268d7f62ee4 && "$(git rev-parse "$new:deploy")" = 7963f5e4a2072b3acf4495a6b7aa7268d7f62ee4 ]] || fail
[[ "$(git rev-parse "$old:docker-compose.yml")" = 32ea3fe90fc6c298fe817ee9b369596be0c6b03c && "$(git rev-parse "$new:docker-compose.yml")" = 32ea3fe90fc6c298fe817ee9b369596be0c6b03c ]] || fail
# Require exact merge commit independently authenticated and checked in CI by operator before manifest creation; fetched SHA and tree must match. No self-attestation of untrusted manifest.
git merge-base --is-ancestor "$old" "$review_head" || fail
[[ "$(git rev-list --count "$old..$review_head")" = "$count_head" && "$(git rev-list --count "$old..$new")" = "$count_total" ]] || fail
[[ "$(git diff --name-only "$old" "$new"|sort|sha)" = "$diffpin" ]] || fail
# Exact independently computed path-set hash plus scope. No migrations, deps or deploy tooling changed.
git diff --name-only -z "$old" "$new"|python3 -I -c 'import sys,re
p=sys.stdin.buffer.read().split(b"\0"); assert p[-1]==b"" and len(p)==30
for path in p[:-1]:
 v=path.decode("ascii");assert re.fullmatch(r"[A-Za-z0-9._/-]+",v) and ".." not in v
 assert v.startswith(("backend/app/","backend/tests/","backend/native_tests/","frontend/app/","frontend/tests/")) or v=="docs/canary-successor-v2.md"
' >/dev/null 2>&1 || fail
[[ "$(gitsource "$new")" = "$backend_source_pin" && "$(gitsource "$new" frontend/app)" = "$frontend_source_pin" ]] || fail
! git show-ref --verify --quiet "refs/heads/$newbranch" || fail
stage=IDLE_PREBUILD
idle && safe_unchanged && [[ "$(tuple|sha)" = "$tuplepin" ]] || fail
stage=BACKUP
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup="$backup_root/test-update-$stamp"
mkdir -m 700 "$backup" || fail
printf '%s\n' "$raw_before" > "$backup/raw-schedule-hash-before"
cp --preserve=mode,ownership,timestamps -- .env "$backup/env" || fail
[[ "$(stat -c '%u:%a:%h' "$backup/env")" = '0:600:1' && "$(sha256sum "$backup/env"|cut -d' ' -f1)" = "$envpin" ]] || fail
backup_binding || fail
previous_backup=$(cat "$backup_root/latest-verified")
WB_ASSISTANT_UPDATE_LOCK_HELD=1 bash deploy/backup-vps.sh --prepare-only "$PWD/deploy/backup_retention.py" >/dev/null 2>&1 || fail
backup_stamp=$(cat "$backup_root/latest-verified")
[[ "$backup_stamp" =~ ^[0-9]{8}T[0-9]{6}Z$ && "$backup_stamp" != "$previous_backup" && ( "$backup_stamp" = "$stamp" || "$backup_stamp" > "$stamp" ) ]] || fail
python3 -I - "$backup_stamp" "$backup/env" "$backup_root" "$secret_file" <<'PY_BACKUP'
import pathlib,sys,stat,tarfile,hashlib
sys.path.insert(0,"deploy")
import backup_retention
root=pathlib.Path(sys.argv[3])
stamp=sys.argv[1]
backup_retention.verify(root,stamp)
for suffix in ("postgres.dump","data.tar.gz","config.tar.gz","verified.json"):
 p=root/(stamp+"."+suffix); st=p.stat()
 assert st.st_uid==0 and stat.S_IMODE(st.st_mode)==0o600
with tarfile.open(root/(stamp+".config.tar.gz"),"r:gz") as tar:
 assert tar.extractfile(".env").read()==pathlib.Path(sys.argv[2]).read_bytes()
 source=pathlib.Path(sys.argv[4]); meta=source.lstat(); member=tar.getmember("fernet.key")
 assert stat.S_ISREG(meta.st_mode) and meta.st_uid==meta.st_gid==10001 and stat.S_IMODE(meta.st_mode)==0o400 and meta.st_nlink==1
 assert member.isreg() and (member.uid,member.gid,member.mode)==(meta.st_uid,meta.st_gid,stat.S_IMODE(meta.st_mode))
 assert tar.extractfile(member).read()==source.read_bytes()
PY_BACKUP
idle && safe_unchanged && [[ "$(tuple|sha)" = "$tuplepin" ]] || fail
rollbacktag="$backend_image:test-update-rollback-$stamp"
frontrollbacktag="$frontend_image:test-update-rollback-$stamp"
docker image tag "$oldimage" "$rollbacktag" >/dev/null 2>&1 || fail
[[ "$(docker image inspect -f '{{.Id}}' "$rollbacktag")" = "$oldimage" ]] || fail
docker image tag "$oldfrontimage" "$frontrollbacktag" >/dev/null 2>&1 || fail
[[ "$(docker image inspect -f '{{.Id}}' "$frontrollbacktag")" = "$oldfrontimage" ]] || fail
printf '%s\n' "$old" "$oldbranch" "$oldimage" "$oldfrontimage" "$oldfrontbuild" "$rollbacktag" "$frontrollbacktag" "$old_frontend_source_pin" "$frontend_source_pin" "$envpin" "$schemapin" "$publication" "$flagpin" "$statepin" "$modelpin" "$secretpin" "$otherpin" "$backup_stamp" "$manifest_sha" > "$backup/metadata"
# Technical continuity evidence for a later independent preflight; not an
# operational successor attestation. Restrict to existing project service IDs,
# image/start timestamps, host boot ID, UTC and hashes. No full env or DB output.
old_failed_pin=$(failedpin) || fail
old_history_pin=$(historypin) || fail
boot_pin=$(cat /proc/sys/kernel/random/boot_id) || fail
old_verified_utc=$(date -u +%Y-%m-%dT%H:%M:%S+00:00) || fail
[[ $old_failed_pin =~ ^[a-f0-9]{64}$ && $old_history_pin =~ ^[a-f0-9]{64}$ &&
   $boot_pin =~ ^[a-f0-9-]{36}$ && "$(tuple|sha)" = "$tuplepin" ]] || fail
{
 printf 'verified_utc=%s\n' "$old_verified_utc"
 printf 'old_config_sha256=%s\nold_selection_snapshot_sha256=%s\nold_history_sha256=%s\n' "$OLD_CONFIG_PIN" "$old_failed_pin" "$old_history_pin"
 printf 'boot_id=%s\n' "$boot_pin"
 tuple
} > "$backup/old-runtime-evidence"
safe_unchanged || fail
stage=BUILD
phase=source
# Existing running containers are immutable; no app downtime until verified build.
git switch -c "$newbranch" "$new" >/dev/null 2>&1 || fail
[[ "$(git rev-parse HEAD)" = "$new" && "$(git rev-parse HEAD^{tree})" = "$tree" ]] && sourceclean || fail
[[ "$(cfg "$new"|config_normal)" = "$normalpin" ]] && cfg "$new"|config_safe "$new" || fail
prospective=$(cfgraw "$new")
disk_ok || fail
WB_RELEASE_SHA="$new" dc build backend >/dev/null 2>&1 || fail
newimage=$(docker image inspect -f '{{.Id}}' "$backend_image")
newsource=$(hostsource)
[[ "$newimage" != "$oldimage" && "$newsource" = "$backend_source_pin" && "$(gitsource "$new")" = "$newsource" && "$(imagesource "$newimage")" = "$newsource" ]] || fail
disk_ok || fail
WB_RELEASE_SHA="$new" dc build frontend >/dev/null 2>&1 || fail
newfrontimage=$(docker image inspect -f '{{.Id}}' "$frontend_image")
newfrontsource=$(hostsource frontend/app); newfrontbuild=$(imagefrontbuild "$newfrontimage")
[[ "$newfrontimage" != "$oldfrontimage" && "$newfrontsource" = "$frontend_source_pin" &&
   "$(gitsource "$new" frontend/app)" = "$newfrontsource" &&
   "$(imagefrontsource "$newfrontimage")" = "$newfrontsource" &&
   "$newfrontbuild" =~ ^[a-f0-9]{64}$ && "$newfrontbuild" != "$oldfrontbuild" ]] || fail
idle && safe_unchanged && [[ "$(tuple|sha)" = "$tuplepin" && "$(model_attest)" = "$modelpin" ]] || fail
stage=STOP_OLD_APP
phase=stopping
dc stop -t 90 worker >/dev/null 2>&1 || fail
idle && safe_unchanged || fail
dc stop -t 90 backend >/dev/null 2>&1 || fail
dc stop -t 90 frontend >/dev/null 2>&1 || fail
app_stopped && idle && safe_unchanged || fail
printf 'stopped_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" > "$backup/app-stopped-evidence"
stage=RECREATE
phase=replacing
[[ "$(cfgraw "$new")" = "$prospective" && "$(cfg "$new"|config_normal)" = "$normalpin" ]] && cfg "$new"|config_safe "$new" || fail
recreate "$new" backend && recreate "$new" worker && recreatefront "$new" || fail
stage=VERIFY
svc backend "$newimage" "$new" && svc worker "$newimage" "$new" && frontsvc "$newfrontimage" "$newfrontsource" "$newfrontbuild" || fail
[[ "$(containersource "$(dc ps -q backend)")" = "$newsource" && "$(containersource "$(dc ps -q worker)")" = "$newsource" ]] || fail
router backend && router worker && [[ "$(model_attest)" = "$modelpin" ]] && health "$new" || fail
[[ "$(git rev-parse HEAD)" = "$new" && "$(git rev-parse HEAD^{tree})" = "$tree" && "$(cfgraw "$new")" = "$prospective" ]] && safe_unchanged && canary_env_file_blank || fail
raw_after=$(raw_settingspin) || fail
[[ $raw_after =~ ^[a-f0-9]{64}$ ]] || fail
printf '%s\n' "$raw_after" > "$backup/raw-schedule-hash-after"
if [[ "$raw_before" != "$raw_after" ]];then echo "NORMAL_SCHEDULER_RUNTIME_METADATA_CHANGED_POLICY_UNCHANGED";fi
new_failed_pin=$(failedpin) || fail
new_history_pin=$(historypin) || fail
new_verified_utc=$(date -u +%Y-%m-%dT%H:%M:%S+00:00) || fail
[[ "$new_failed_pin" = "$old_failed_pin" && "$new_history_pin" = "$old_history_pin" &&
   "$(cat /proc/sys/kernel/random/boot_id)" = "$boot_pin" ]] || fail
{
 printf 'verified_utc=%s\nboot_id=%s\n' "$new_verified_utc" "$boot_pin"
 printf 'new_release=%s\nnew_tree=%s\nstrict_cutoff_unchanged=%s\n' "$new" "$tree" "$WB_LIVE_CANARY_RELEASE_SINCE"
 printf 'old_selection_snapshot_sha256=%s\nold_history_sha256=%s\n' "$new_failed_pin" "$new_history_pin"
 tuple
} > "$backup/new-runtime-evidence"
safe_unchanged || fail
phase=none
trap - EXIT INT TERM
unlock_maintenance
# Do not auto-rollback after releasing the quiescence lock. A new job or
# changed state is a HOLD for separately authorized recovery, not a reset.
stage=POSTUNLOCK
if ! (health "$new" && svc backend "$newimage" "$new" && svc worker "$newimage" "$new" &&
      frontsvc "$newfrontimage" "$newfrontsource" "$newfrontbuild" && safe_unchanged);then
 echo "POSTCHECK_HOLD REAL0_EXPECTED; INSPECT WITHOUT RESET" >&2
 exit 1
fi
printf 'post_unlock_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" > "$backup/post-unlock-health"
echo "TEST_BACKEND_WORKER_FRONTEND_UPDATE_OK $new $stamp $backup_stamp"
echo "MODEL_UNCHANGED STRICT_REAL0_OLD_CUTOFF PUBLICATION_DISABLED OLD_FAILED_SELECTION_RETAINED FRONTEND_REBUILT"
echo "POSTCHECK_OK_AFTER_UNLOCK; NO_MODEL_GENERATION_OR_SUCCESSOR_ACTIVATION_PERFORMED"
