#!/usr/bin/env bash
# TEST-only guarded, backend/worker/frontend schema-compatible update; current model and all safety settings remain unchanged. No live activation, external publication,
# model download/deletion, policy edits, or automatic DB restore. Operator supplies private
# independently verified release/host pins in a root-owned 0600 inert manifest; never commit it.
# Normal app startup can update documented scheduler runtime metadata and queue state.
set -Eeuo pipefail
umask 077
export LC_ALL=C
stage=PRECHECK
phase=none
fail(){ echo "GUARD_STOP $stage" >&2; exit 1; }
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
manifest=$(python3 -I - "$2" 2>/dev/null <<'PY_MANIFEST'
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
assert v["old"]=="db4ca7471f95892343a8e73f558468290027ce7f"
assert v["oldtree"]=="ecda8fb35efada75a8edd14e641cf51d500eb0e1"
assert v["review_head"]=="5c9bb3b0999c1781e1166eecb981446789707d50"
assert v["new"]=="f2589b00b51ed6df0e5141cc04b6f36c55dc9aa8"
assert v["tree"]=="75ae37d3c5423884c1e3b4a66d1840996a5ec378"
assert v["old_backend_source_pin"]=="b81e2be0010371d01db26db73b23219a19a2fb60f1aaa454402615ec04f24783"
assert v["backend_source_pin"]=="559c7727c85c0c5071f9ca1e5b291f1e0924d40914b4d52dda5c925c88de88ed"
assert v["old_frontend_source_pin"]=="c7d40d29c4bfe932b09438622a5b0611b26e3a94821d75f76ecac882d5f7b4fc"
assert v["frontend_source_pin"]=="6ddefc4ed6d3c6d5c29b4427939c15265aa7e41fcede2b7e28e27b961faca7db"
assert (v["count_head"],v["count_total"])==("1","1")
assert v["old_frontend_source_pin"]!=v["frontend_source_pin"]
assert v["diffpin"]=="7f777e7cd3c782498875f59b87232c87cb8d018655cc48cf1226a2ae1a3d4064"
for k in ("model","supervisor"):assert re.fullmatch(r"[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*",v[k]) and "cloud" not in v[k].casefold()
assert v["model"]==v["supervisor"]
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
for key in PYTHONOPTIMIZE PYTHONHOME PYTHONPATH PYTHONUSERBASE PYTHONSTARTUP PYTHONINSPECT BASH_ENV ENV DOCKER_HOST DOCKER_CONTEXT COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_ENV_FILES GIT_DIR GIT_WORK_TREE GIT_CONFIG GIT_CONFIG_GLOBAL GIT_CONFIG_SYSTEM GIT_CONFIG_COUNT GIT_SSH GIT_SSH_COMMAND WB_OLLAMA_PRIMARY_THREADS OLLAMA_MODEL OLLAMA_SUPERVISOR_MODEL WB_RELEASE_SHA WB_ENABLE_REAL_PUBLISH WB_LIVE_CANARY_ONLY WB_LIVE_CANARY_RELEASE_SINCE WB_LIVE_CANARY_MODEL_ATTESTATION WB_OZON_TEST_CANDIDATE_ONLY WB_OZON_TEST_CANDIDATE_SINCE WB_OZON_TEST_CANDIDATE_MODELS WB_OZON_TEST_APPROVAL_ONLY; do [[ ! -v $key ]] || fail; done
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
# All seven optional phase/canary env keys must stay off; no env edits.
canary_env_file_blank(){
 python3 -I -c 'import pathlib,re
b=pathlib.Path(".env").read_bytes()
assert b.endswith(b"\n") and b"\r" not in b and b"\0" not in b
for key in (b"WB_LIVE_CANARY_ONLY",b"WB_LIVE_CANARY_RELEASE_SINCE",b"WB_LIVE_CANARY_MODEL_ATTESTATION",b"WB_OZON_TEST_CANDIDATE_ONLY",b"WB_OZON_TEST_CANDIDATE_SINCE",b"WB_OZON_TEST_CANDIDATE_MODELS",b"WB_OZON_TEST_APPROVAL_ONLY"):
 lines=[x for x in b.splitlines(keepends=True) if re.match(rb"^\s*(?:export\s+)?"+key+rb"(?:[^A-Za-z0-9_]|$)",x)]
 assert lines in ([],[key+b"=\n"])
' >/dev/null 2>&1
}
config_normal(){
 python3 -I -c 'import json,sys,hashlib
x=json.load(sys.stdin)
for s in ("backend","worker"):
 e=x["services"][s]["environment"]; e.pop("WB_RELEASE_SHA",None)
 for key in ("WB_OZON_TEST_CANDIDATE_ONLY","WB_OZON_TEST_CANDIDATE_SINCE","WB_OZON_TEST_CANDIDATE_MODELS","WB_OZON_TEST_APPROVAL_ONLY"):
  assert key in e and e[key]==""
print(hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest())'
}
cfg(){ WB_RELEASE_SHA="$1" dc config --format json 2>/dev/null; }
cfgraw(){ cfg "$1"|sha; }
config_safe(){
 python3 -I -c 'import json,sys
x=json.load(sys.stdin)
for s in ("backend","worker"):
 e=x["services"][s]["environment"]
 assert e.get("WB_RELEASE_SHA")==sys.argv[1]
 assert e.get("WB_OLLAMA_PRIMARY_THREADS")==sys.argv[2]
 assert e.get("OLLAMA_MODEL")==sys.argv[3] and e.get("OLLAMA_SUPERVISOR_MODEL")==sys.argv[4]
 assert e.get("WB_ENABLE_REAL_PUBLISH")=="0"
 for key in ("WB_LIVE_CANARY_ONLY","WB_LIVE_CANARY_RELEASE_SINCE","WB_LIVE_CANARY_MODEL_ATTESTATION"):
  assert key in e and e[key]==""
 for key in ("WB_OZON_TEST_CANDIDATE_ONLY","WB_OZON_TEST_CANDIDATE_SINCE","WB_OZON_TEST_CANDIDATE_MODELS","WB_OZON_TEST_APPROVAL_ONLY"):
  assert key in e and e[key]==""
' "$1" "$primary_threads" "$model" "$supervisor" "$([[ $1 = "$old" ]] && echo old || echo new)" >/dev/null 2>&1
}
psq(){ dc exec -T postgres psql -X -qAt -v ON_ERROR_STOP=1 -U wb_assistant -d wb_assistant -c "BEGIN READ ONLY; SET LOCAL statement_timeout='5s'; $1; ROLLBACK;" 2>/dev/null; }
archive_idle(){ [[ "$(psq "SELECT count(*) FROM jobs WHERE kind='drafts' AND status IN ('queued','running') AND NOT cancel_requested AND COALESCE(NULLIF(result::jsonb->'archive','null'::jsonb),'false'::jsonb) IS DISTINCT FROM 'false'::jsonb")" = 0 ]]; }
flag_state(){ psq "SELECT count(*)::text||':'||coalesce(max(value::text),'') FROM app_settings WHERE key='editorial_action_cards_enabled'"; }
phase_unused(){
 local mount path
 [[ "$(docker volume inspect -f '{{.Driver}}' "$data_volume")" = local ]] || return 1
 mount=$(docker volume inspect -f '{{.Mountpoint}}' "$data_volume") || return 1
 [[ -d "$mount" && -r "$mount" && -x "$mount" ]] || return 1
 path="$mount/ozon-candidate-provenance-v1"
 [[ ! -e "$path" && ! -L "$path" ]] || return 1
 [[ "$(psq "SELECT count(*) FROM app_settings WHERE key LIKE 'ozon-candidate-provenance%' OR key LIKE 'ozon-one-shot-%'")" = 0 ]]
}
safetystate(){
 phase_unused || return 1
 [[ $mode != pins ]] || stage=PIN01B_TRIAL_FLAG
 [[ "$(flag_state)" =~ ^(0:|1:false)$ ]] || return 1
 [[ $mode != pins ]] || stage=PIN01C_TEST_MODE
 [[ "$(psq "SELECT value::text FROM app_settings WHERE key='test_mode'")" = true ]] || return 1
 [[ $mode != pins ]] || stage=PIN01D_SCHEDULE
 local expected_flags='{"publication_enabled":false,"publication_markets":{"wb":false,"ozon":false,"yandex":false},"drafts_all_history":false}'
 [[ "$(psq "SELECT (jsonb_build_object('publication_enabled',value::jsonb->'publication_enabled','publication_markets',value::jsonb->'publication_markets','drafts_all_history',value::jsonb->'drafts_all_history')='$expected_flags'::jsonb) FROM app_settings WHERE key='automation_schedule'")" = t ]] || return 1
 [[ $mode != pins ]] || stage=PIN01E_CANARY
 [[ "$(psq "SELECT count(*) FROM app_settings WHERE key ILIKE '%canary%' AND value::jsonb IS DISTINCT FROM 'false'::jsonb")" = 0 ]] || return 1
 [[ $mode != pins ]] || stage=PIN01F_LAST_PUBLICATION
 [[ "$(psq "SELECT max(confirmed_at) FROM publication_jobs")" = "$oldlast" ]] || return 1
 [[ $mode != pins ]] || stage=PIN01G_ARCHIVE_QUEUE
 archive_idle || return 1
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
settingspin(){ local x p z; x=$(schedule_policy) || return 1; p=$(pubpin) || return 1; z=$(schema) || return 1; [[ $x =~ ^[a-f0-9]{64}$ && $p =~ ^[a-f0-9]{64}$ && -n "$z" ]] || return 1; printf '%s\n' "$x" "$p" "$z"|sha; }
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
 [[ -z "$(git ls-files --others --exclude-standard backend frontend deploy)" ]] &&
 [[ -z "$(git ls-files --stage -- backend frontend deploy | awk '$1=="120000"||$1=="160000"')" ]]
}
svc(){
 local s=$1 image=$2 rev=$3 cid
 cid=$(dc ps -q "$s" 2>/dev/null) || return 1
 [[ -n "$cid" && "$(docker inspect -f '{{.Image}}' "$cid")" = "$image" ]] || return 1
 [[ "$(docker inspect -f '{{.State.Health.Status}}' "$cid")" = healthy ]] || return 1
 docker exec "$cid" python -I -c 'import os,sys
assert not any(k in os.environ for k in ("PYTHONOPTIMIZE","PYTHONHOME","PYTHONPATH","PYTHONUSERBASE","PYTHONSTARTUP","PYTHONINSPECT"))
assert os.environ.get("WB_RELEASE_SHA")==sys.argv[1]
assert os.environ.get("WB_OLLAMA_PRIMARY_THREADS")==sys.argv[2]
assert os.environ.get("OLLAMA_MODEL")==sys.argv[3] and os.environ.get("OLLAMA_SUPERVISOR_MODEL")==sys.argv[4]
assert os.environ.get("WB_ENABLE_REAL_PUBLISH")=="0"
sys.path.insert(0,"/app")
from app.config import REAL_PUBLISH
assert REAL_PUBLISH is False
for key in ("WB_LIVE_CANARY_ONLY","WB_LIVE_CANARY_RELEASE_SINCE","WB_LIVE_CANARY_MODEL_ATTESTATION"):
 assert key in os.environ and os.environ[key]==""
for key in ("WB_OZON_TEST_CANDIDATE_ONLY","WB_OZON_TEST_CANDIDATE_SINCE","WB_OZON_TEST_CANDIDATE_MODELS","WB_OZON_TEST_APPROVAL_ONLY"):
 assert key in os.environ and os.environ[key]==""
from app import live_canary
assert not live_canary.enabled() and live_canary.config() is None
from app import ozon_candidate_provenance, ozon_one_shot_proof
assert ozon_candidate_provenance.config() is None and not ozon_one_shot_proof.opted_in()
' "$rev" "$primary_threads" "$model" "$supervisor" "$([[ $rev = "$old" ]] && echo old || echo new)" >/dev/null 2>&1 && secret_container "$cid"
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
recreate(){ WB_RELEASE_SHA="$1" dc up -d --no-deps --no-build --force-recreate "$2" >/dev/null 2>&1 && waitsvc "$2"; }
recreatefront(){ WB_RELEASE_SHA="$1" dc up -d --no-deps --no-build --force-recreate frontend >/dev/null 2>&1; }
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
[[ "$schemapin" = 0022 && "$publication" =~ ^[a-f0-9]{64}$ && "$flagpin" =~ ^(0:|1:false)$ && "$raw_before" =~ ^[a-f0-9]{64}$ && "$oldfrontbuild" =~ ^[a-f0-9]{64}$ ]] || fail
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
# PR339 was squash-merged. Fetch the exact tested head, then require both
# independent single-parent commits to share the exact pinned base and tree.
git fetch --no-tags origin refs/pull/339/head >/dev/null 2>&1 || fail
[[ "$(git rev-parse FETCH_HEAD)" = "$review_head" && "$(git rev-parse "$review_head^{tree}")" = "$tree" ]] || fail
[[ "$(git rev-list --parents -n1 "$new")" = "$new $old" && "$(git rev-list --parents -n1 "$review_head")" = "$review_head $old" ]] || fail
[[ "$(git rev-list --first-parent "$old..$new")" = "$new" ]] || fail
[[ "$(git rev-parse "$old:backend/migrations")" = 91f8c69ce81d152fd360bd83b3d158629f5ed001 && "$(git rev-parse "$new:backend/migrations")" = 91f8c69ce81d152fd360bd83b3d158629f5ed001 && "$(git rev-parse "$old:deploy")" = 7963f5e4a2072b3acf4495a6b7aa7268d7f62ee4 && "$(git rev-parse "$new:deploy")" = 7963f5e4a2072b3acf4495a6b7aa7268d7f62ee4 ]] || fail
[[ "$(git rev-parse "$old:docker-compose.yml")" = 32ea3fe90fc6c298fe817ee9b369596be0c6b03c && "$(git rev-parse "$new:docker-compose.yml")" = 32ea3fe90fc6c298fe817ee9b369596be0c6b03c ]] || fail
# Require exact merge commit independently authenticated and checked in CI by operator before manifest creation; fetched SHA and tree must match. No self-attestation of untrusted manifest.
git merge-base --is-ancestor "$old" "$review_head" || fail
[[ "$(git rev-list --count "$old..$review_head")" = "$count_head" && "$(git rev-list --count "$old..$new")" = "$count_total" && "$(git rev-list --first-parent --count "$old..$new")" = 1 ]] || fail
[[ "$(git diff --name-only "$old" "$new"|sort|sha)" = "$diffpin" ]] || fail
# Exact independently computed path-set hash plus scope. No migrations, deps or deploy tooling changed.
git diff --name-only -z "$old" "$new"|python3 -I -c 'import sys,re
p=sys.stdin.buffer.read().split(b"\0"); assert p[-1]==b"" and len(p)==11
for path in p[:-1]:
 v=path.decode("ascii");assert re.fullmatch(r"[A-Za-z0-9._/-]+",v) and ".." not in v
 assert v.startswith(("backend/app/","backend/tests/","backend/native_tests/","frontend/app/","frontend/tests/"))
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
phase=none
trap - EXIT INT TERM
unlock_maintenance
echo "TEST_BACKEND_WORKER_FRONTEND_UPDATE_OK $new $stamp $backup_stamp"
echo "MODEL_UNCHANGED PUBLICATION_DISABLED ARCHIVE_PAUSED FRONTEND_REBUILT"
echo "POSTCHECK_REQUIRED_AFTER_UNLOCK; NO_MODEL_GENERATION_PERFORMED"
