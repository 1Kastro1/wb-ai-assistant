#!/usr/bin/env bash
# TEST-only guarded, schema-compatible compose update; explicitly authorized archive-off. No live activation, external publication,
# model download/deletion, automatic DB restore, or prior-model restart. Operator supplies private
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
policy_variant=armed
if [[ $# = 2 && $1 = --pins ]];then mode=pins
else
 [[ $# = 8 && $1 = --apply-test-only-quiet-env-schedule-and-archive-disarm-authorized ]] || fail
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
keys="old oldtree checkpoint_a checkpoint_b checkpoint_c review_head new tree diffpin backend_source_pin frontend_source_pin oldmodel model model_digest supervisor oldbranch newbranch oldlast repo_dir backup_root update_lock secret_file containerd_root data_volume backend_image frontend_image cpu_quota cpu_period primary_threads model_family model_size count_a count_b count_c count_head count_new count_total".split()
v={}
for line in data.decode("ascii").splitlines():
 k,sep,x=line.partition("=");assert sep and k in keys and k not in v and x and not any(c.isspace() for c in x)
 v[k]=x
assert set(v)==set(keys)
for k in "old oldtree checkpoint_a checkpoint_b checkpoint_c review_head new tree".split():assert re.fullmatch(r"[a-f0-9]{40}",v[k])
for k in "diffpin backend_source_pin frontend_source_pin model_digest".split():assert re.fullmatch(r"[a-f0-9]{64}",v[k])
assert len({v[k] for k in ("old","checkpoint_a","checkpoint_b","checkpoint_c","review_head","new")})==6
for k in ("oldmodel","model","supervisor"):assert re.fullmatch(r"[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*",v[k]) and "cloud" not in v[k].casefold()
assert v["model"]!=v["oldmodel"] and v["model"]==v["supervisor"]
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
for k in ("cpu_quota","cpu_period","primary_threads","count_a","count_b","count_c","count_head","count_new","count_total"):
 assert re.fullmatch(r"[1-9][0-9]{0,8}",v[k])
assert 1<=int(v["primary_threads"])<=16 and int(v["primary_threads"])<=-(-int(v["cpu_quota"])//int(v["cpu_period"]))
for k in keys:print(v[k])
print(hashlib.sha256(data).hexdigest())
print(lock_identity)
PY_MANIFEST
) || fail
mapfile -t pin_values <<< "$manifest"
unset manifest
pin_keys=(old oldtree checkpoint_a checkpoint_b checkpoint_c review_head new tree diffpin backend_source_pin frontend_source_pin oldmodel model model_digest supervisor oldbranch newbranch oldlast repo_dir backup_root update_lock secret_file containerd_root data_volume backend_image frontend_image cpu_quota cpu_period primary_threads model_family model_size count_a count_b count_c count_head count_new count_total manifest_sha lock_identity)
[[ ${#pin_values[@]} = ${#pin_keys[@]} ]] || fail
for i in "${!pin_keys[@]}";do printf -v "${pin_keys[i]}" '%s' "${pin_values[i]}";done
unset pin_values pin_keys i
[[ $manifest_sha =~ ^[a-f0-9]{64}$ && $lock_identity =~ ^[0-9]+:[0-9]+$ ]] || fail
[[ $mode = pins || "$manifest_sha" = "$manifestpin" ]] || fail
stage=PRE02_REF_FORMAT
git check-ref-format --branch "$oldbranch" >/dev/null 2>&1 || fail
git check-ref-format --branch "$newbranch" >/dev/null 2>&1 || fail
stage=PRE03_INHERITED_ENV
for key in PYTHONOPTIMIZE PYTHONHOME PYTHONPATH PYTHONUSERBASE PYTHONSTARTUP PYTHONINSPECT BASH_ENV ENV DOCKER_HOST DOCKER_CONTEXT COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_ENV_FILES GIT_DIR GIT_WORK_TREE GIT_CONFIG GIT_CONFIG_GLOBAL GIT_CONFIG_SYSTEM GIT_CONFIG_COUNT GIT_SSH GIT_SSH_COMMAND WB_OLLAMA_PRIMARY_THREADS OLLAMA_MODEL OLLAMA_SUPERVISOR_MODEL WB_RELEASE_SHA WB_ENABLE_REAL_PUBLISH WB_LIVE_CANARY_ONLY WB_LIVE_CANARY_RELEASE_SINCE WB_LIVE_CANARY_MODEL_ATTESTATION; do [[ ! -v $key ]] || fail; done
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
# The new release adds three canary env keys with blank defaults; never enable any.
canary_env_file_blank(){
 python3 -I -c 'import pathlib,re
b=pathlib.Path(".env").read_bytes()
assert b.endswith(b"\n") and b"\r" not in b and b"\0" not in b
for key in (b"WB_LIVE_CANARY_ONLY",b"WB_LIVE_CANARY_RELEASE_SINCE",b"WB_LIVE_CANARY_MODEL_ATTESTATION"):
 lines=[x for x in b.splitlines(keepends=True) if re.match(rb"^\s*(?:export\s+)?"+key+rb"(?:[^A-Za-z0-9_]|$)",x)]
 assert lines in ([],[key+b"=\n"])
' >/dev/null 2>&1
}
config_normal(){
 python3 -I -c 'import json,sys,hashlib
x=json.load(sys.stdin)
for s in ("backend","worker"):
 e=x["services"][s]["environment"]; e.pop("WB_RELEASE_SHA",None); e.pop("WB_OLLAMA_PRIMARY_THREADS",None); e.pop("OLLAMA_MODEL",None); e.pop("WB_ENABLE_REAL_PUBLISH",None)
 for key in ("WB_LIVE_CANARY_ONLY","WB_LIVE_CANARY_RELEASE_SINCE","WB_LIVE_CANARY_MODEL_ATTESTATION"):
  assert key not in e or e[key]==""
  e.pop(key,None)
print(hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest())'
}
cfg(){ WB_RELEASE_SHA="$1" dc config --format json 2>/dev/null; }
cfgraw(){ cfg "$1"|sha; }
config_threads(){
 python3 -I -c 'import json,sys
x=json.load(sys.stdin)
for s in ("backend","worker"):
 e=x["services"][s]["environment"]
 assert e.get("WB_RELEASE_SHA")==sys.argv[1]
 assert e.get("WB_OLLAMA_PRIMARY_THREADS","")==sys.argv[2]
 assert e.get("OLLAMA_MODEL")==sys.argv[3] and e.get("OLLAMA_SUPERVISOR_MODEL")==sys.argv[4]
 assert sys.argv[5] in ("armed","safe")
 assert e.get("WB_ENABLE_REAL_PUBLISH","")==("I_EXPLICITLY_AUTHORIZE_REAL_PUBLISH" if sys.argv[5]=="armed" else "0")
 assert sys.argv[6] in ("old","new")
 for key in ("WB_LIVE_CANARY_ONLY","WB_LIVE_CANARY_RELEASE_SINCE","WB_LIVE_CANARY_MODEL_ATTESTATION"):
  assert (key not in e) if sys.argv[6]=="old" else (key in e and e[key]=="")
' "$1" "$2" "$3" "$supervisor" "$4" "$([[ $1 = "$old" ]] && echo old || echo new)" >/dev/null 2>&1
}
psq(){ dc exec -T postgres psql -X -qAt -v ON_ERROR_STOP=1 -U wb_assistant -d wb_assistant -c "BEGIN READ ONLY; SET LOCAL statement_timeout='5s'; $1; ROLLBACK;" 2>/dev/null; }
archive_idle(){ [[ "$(psq "SELECT count(*) FROM jobs WHERE kind='drafts' AND status IN ('queued','running') AND NOT cancel_requested AND COALESCE(NULLIF(result::jsonb->'archive','null'::jsonb),'false'::jsonb) IS DISTINCT FROM 'false'::jsonb")" = 0 ]]; }
flag_state(){ psq "SELECT count(*)::text||':'||coalesce(max(value::text),'') FROM app_settings WHERE key='editorial_action_cards_enabled'"; }
safetystate(){
 [[ $mode != pins ]] || stage=PIN01B_TRIAL_FLAG
 [[ "$(flag_state)" =~ ^(0:|1:false)$ ]] || return 1
 [[ $mode != pins ]] || stage=PIN01C_TEST_MODE
 [[ "$(psq "SELECT value::text FROM app_settings WHERE key='test_mode'")" = true ]] || return 1
 [[ $mode != pins ]] || stage=PIN01D_SCHEDULE
 local expected_flags
 if [[ "$policy_variant" = armed ]];then expected_flags='{"publication_enabled":true,"publication_markets":{"wb":true,"ozon":true,"yandex":false},"drafts_all_history":true}'
 elif [[ "$policy_variant" = disarmed ]];then expected_flags='{"publication_enabled":false,"publication_markets":{"wb":false,"ozon":false,"yandex":false},"drafts_all_history":false}'
 else return 1;fi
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
mode=sys.argv[1]
assert mode in ("armed","disarmed","project-disarm")
armed=mode!="disarmed"
assert raw["drafts_all_history"] is armed # authorized exact archive-on -> off; no queued archive jobs allowed
assert raw["publication_enabled"] is armed and raw["publication_markets"]=={"wb":armed,"ozon":armed,"yandex":False}
assert all(type(x) is bool for x in raw["publication_markets"].values())
if mode=="project-disarm":
 raw={**raw,"publication_enabled":False,"publication_markets":{"wb":False,"ozon":False,"yandex":False},"drafts_all_history":False}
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
' "${1:-$policy_variant}" 2>/dev/null
}
settingspin(){ local x p z; x=$(schedule_policy "${1:-$policy_variant}") || return 1; p=$(pubpin) || return 1; z=$(schema) || return 1; [[ $x =~ ^[a-f0-9]{64}$ && $p =~ ^[a-f0-9]{64}$ && -n "$z" ]] || return 1; printf '%s\n' "$x" "$p" "$z"|sha; }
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
 local s=$1 image=$2 rev=$3 threads=$4 effective_model=$5 expected_magic=$6 cid
 cid=$(dc ps -q "$s" 2>/dev/null) || return 1
 [[ -n "$cid" && "$(docker inspect -f '{{.Image}}' "$cid")" = "$image" ]] || return 1
 [[ "$(docker inspect -f '{{.State.Health.Status}}' "$cid")" = healthy ]] || return 1
 docker exec "$cid" python -I -c 'import os,sys
assert not any(k in os.environ for k in ("PYTHONOPTIMIZE","PYTHONHOME","PYTHONPATH","PYTHONUSERBASE","PYTHONSTARTUP","PYTHONINSPECT"))
assert os.environ.get("WB_RELEASE_SHA")==sys.argv[1]
assert os.environ.get("WB_OLLAMA_PRIMARY_THREADS","")==sys.argv[2]
assert os.environ.get("OLLAMA_MODEL")==sys.argv[3]
assert os.environ.get("OLLAMA_SUPERVISOR_MODEL")==sys.argv[4]
assert sys.argv[5] in ("armed","safe")
assert os.environ.get("WB_ENABLE_REAL_PUBLISH")==("I_EXPLICITLY_AUTHORIZE_REAL_PUBLISH" if sys.argv[5]=="armed" else "0")
import sys; sys.path.insert(0,"/app")
from app.config import REAL_PUBLISH
assert REAL_PUBLISH is (sys.argv[5]=="armed")
assert sys.argv[6] in ("old","new")
for key in ("WB_LIVE_CANARY_ONLY","WB_LIVE_CANARY_RELEASE_SINCE","WB_LIVE_CANARY_MODEL_ATTESTATION"):
 assert (key not in os.environ) if sys.argv[6]=="old" else (key in os.environ and os.environ[key]=="")
if sys.argv[6]=="new":
 from app import live_canary
 assert not live_canary.enabled() and live_canary.config() is None
' "$rev" "$threads" "$effective_model" "$supervisor" "$expected_magic" "$([[ $rev = "$old" ]] && echo old || echo new)" >/dev/null 2>&1 && secret_container "$cid"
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
# Byte-exact authorized magic line disarm followed by model+CPU change; no sourcing or displaying .env.
env_edit(){
 python3 -I - "$1" "$envpin" "$backup/env" "$oldmodel" "$model" "$supervisor" "$primary_threads" <<'PY'
import os, stat, hashlib, tempfile,sys,re
action,expected,backup,oldmodel,newmodel,supervisor,threads=sys.argv[1:]
oldmodel,newmodel,supervisor,threads=(x.encode("ascii") for x in (oldmodel,newmodel,supervisor,threads))
path=".env"
def require(v):
 if not v: raise SystemExit(1)
def read(p):
 fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW)
 with os.fdopen(fd,"rb") as f:
  s=os.fstat(f.fileno()); require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==0 and stat.S_IMODE(s.st_mode)==0o600)
  return f.read(),s
def digest(b): return hashlib.sha256(b).hexdigest()
original,oldstat=read(backup); require(digest(original)==expected)
b,s=read(path); require(s.st_uid==oldstat.st_uid and s.st_gid==oldstat.st_gid and stat.S_IMODE(s.st_mode)==stat.S_IMODE(oldstat.st_mode))
require(original.endswith(b"\n") and b"\r" not in original and b"\0" not in original)
# Reject duplicate, ambiguous, exported, quoted, or multiline relevant keys.
lines=original.splitlines(keepends=True)
def matching(key):
 return [i for i,line in enumerate(lines) if re.match(rb"^\s*(?:export\s+)?"+key+rb"(?:\s|=|$)",line)]
m=matching(b"OLLAMA_MODEL"); t=matching(b"WB_OLLAMA_PRIMARY_THREADS"); v=matching(b"OLLAMA_SUPERVISOR_MODEL"); p=matching(b"WB_ENABLE_REAL_PUBLISH")
require(len(p)==1 and lines[p[0]]==b"WB_ENABLE_REAL_PUBLISH=I_EXPLICITLY_AUTHORIZE_REAL_PUBLISH\n")
lines[p[0]]=b"WB_ENABLE_REAL_PUBLISH=0\n"
disarmed=b"".join(lines)
require(not t and len(m)<=1 and len(v)==1 and lines[v[0]]==b"OLLAMA_SUPERVISOR_MODEL="+supervisor+b"\n")
if m:
 require(lines[m[0]]==b"OLLAMA_MODEL="+oldmodel+b"\n"); lines[m[0]]=b"OLLAMA_MODEL="+newmodel+b"\n"
else: lines.append(b"OLLAMA_MODEL="+newmodel+b"\n")
lines.append(b"WB_OLLAMA_PRIMARY_THREADS="+threads+b"\n")
payload=b"".join(lines)
if action in ("inspect","project"):
 require(b==original)
 if action=="project": print(digest(disarmed))
 raise SystemExit(0)
elif action=="disarm":
 require(b==original); payload=disarmed
elif action=="apply":
 require(b==disarmed)
elif action=="verify_disarmed":
 require(b==disarmed); raise SystemExit(0)
elif action=="verify":
 require(b==payload); raise SystemExit(0)
elif action=="restore":
 require(b in (original,disarmed,payload)); payload=disarmed
else: raise SystemExit(1)
if b==payload: raise SystemExit(0)
fd,tmp=tempfile.mkstemp(prefix=".test-env-",dir=".")
try:
 with os.fdopen(fd,"wb") as f:
  os.fchown(f.fileno(),s.st_uid,s.st_gid); os.fchmod(f.fileno(),0o600); f.write(payload); f.flush(); os.fsync(f.fileno())
 b2,s2=read(path); require(b2==b and (s2.st_ino,s2.st_dev)==(s.st_ino,s.st_dev))
 require(read(tmp)[0]==payload)
 os.replace(tmp,path)
 d=os.open(".",os.O_RDONLY|os.O_DIRECTORY)
 try: os.fsync(d)
 finally: os.close(d)
 require(read(path)[0]==payload)
finally:
 if os.path.exists(tmp): os.unlink(tmp)
PY
}
waitsvc(){ local s=$1 n; for n in {1..90};do
 local c; c=$(dc ps -q "$s" 2>/dev/null) || return 1
 if [[ -n $c && "$(docker inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null)" = healthy ]];then return 0;fi
 sleep 2
 done; return 1; }
recreate(){ WB_RELEASE_SHA="$1" dc up -d --no-deps --no-build --force-recreate "$2" >/dev/null 2>&1 && waitsvc "$2"; }
recreatefront(){ WB_RELEASE_SHA="$1" dc up -d --no-deps --no-build --force-recreate frontend >/dev/null 2>&1; }
restore_source(){
 [[ "$(git symbolic-ref --short HEAD)" = "$newbranch" || "$(git symbolic-ref --short HEAD)" = "$oldbranch" ]] || return 1
 # First restore only safe old configuration, even if source restoration fails.
 env_edit restore >/dev/null 2>&1 &&
 [[ "$(envsha)" = "$disarmed_envpin" ]] &&
 env_edit verify_disarmed >/dev/null 2>&1 || return 1
 sourceclean || return 1
 git switch "$oldbranch" >/dev/null 2>&1 &&
 [[ "$(git rev-parse HEAD)" = "$old" ]] &&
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
# A restricted old-model rollback is files/images/config only. Never restart its
# worker, backend or accessible frontend. No automatic DB restore or cleanup.
app_stopped(){
 local s c
 for s in backend worker frontend;do
  c=$(dc ps --all -q "$s" 2>/dev/null) || return 1
  if [[ -n "$c" ]];then [[ "$(docker inspect -f '{{.State.Running}}' "$c")" = false ]] || return 1;fi
 done
}
rollback(){
 local rc=$?; trap - EXIT INT TERM
 trap unlock_maintenance EXIT
 [[ $rc != 0 ]] || return 0
 if [[ $phase = none ]];then echo "GUARD_STOP $stage";exit "$rc";fi
 echo "ROLLBACK_BEGIN $stage"
 # All stops occur only after the natural maintenance-lock drain and repeated idle
 # assertion. If a race occurred, HOLD instead of forcing a competing job.
 if ! app_stopped;then
  idle || { echo ROLLBACK_HOLD_BUSY;exit "$rc"; }
  dc stop -t 90 worker >/dev/null 2>&1 && idle && dc stop -t 90 frontend backend >/dev/null 2>&1 && app_stopped || { echo ROLLBACK_HOLD_STOP;exit "$rc"; }
 fi
 if ! restore_source;then echo ROLLBACK_FAILED_SOURCE;exit "$rc";fi
 # Ambiguous connection result: inspect both exact authorized states; never restore armed flags.
 if [[ ${disarm_attempted:-0} = 1 ]];then
  policy_variant=disarmed;statepin=$projected_disarmed_statepin
  if ! same_db;then policy_variant=armed;statepin=$armed_statepin; same_db || { echo ROLLBACK_HOLD_UNKNOWN_DISARM_POLICY;exit "$rc"; };echo ROLLBACK_HOLD_DISARM_NOT_COMMITTED_APP_STOPPED;fi
 fi
 if app_stopped && [[ "$(git rev-parse HEAD^{tree})" = "$oldtree" && "$(envsha)" = "$disarmed_envpin" && "$(cfgraw "$old")" = "$rollback_configpin" &&
    "$(untouched|sha)" = "$otherpin" && "$(secret_metadata)" = "$secretpin" ]] && same_db;then
  raw_rollback=$(raw_settingspin) || { echo ROLLBACK_FAILED_RAW_PIN;exit "$rc"; }
  printf '%s\n' "$raw_rollback" > "$backup/raw-schedule-hash-rollback"
  echo "ROLLBACK_ARTIFACTS_RESTORED_MAGIC_DISARMED_APP_STOPPED $old"
  echo "HOLD_RESTRICTED_PRIOR_MODEL_NO_RESTART"
 else echo ROLLBACK_FAILED_VERIFY; fi
 exit "$rc"
}
if [[ $mode = pins ]];then
 stage=PIN01_SOURCE
 [[ "$(git symbolic-ref --short HEAD)" = "$oldbranch" && "$(git rev-parse HEAD)" = "$old" && "$(git rev-parse HEAD^{tree})" = "$oldtree" ]] && sourceclean && safetystate || fail
 stage=PIN02_ENV_FILE
 [[ "$(stat -c '%u:%a:%h:%F' .env)" = '0:600:1:regular file' && ! -L .env ]] || fail
 stage=PIN03_SECRET_METADATA
 secret_path "$old" && secret_metadata >/dev/null && canary_env_file_blank || fail
 stage=PIN04_COMPOSE
 cfg "$old"|config_threads "$old" "" "$oldmodel" armed || fail
 stage=PIN05_ENV_MAGIC
 # Exact canonical old line, no raw .env output.
 python3 -I -c 'import pathlib,re; b=pathlib.Path(".env").read_bytes(); assert b.endswith(b"\n") and b"\r" not in b and b"\0" not in b
lines= [x for x in b.splitlines(keepends=True) if re.match(rb"^\s*(?:export\s+)?WB_ENABLE_REAL_PUBLISH(?:\s|=|$)",x)]
assert lines==[b"WB_ENABLE_REAL_PUBLISH=I_EXPLICITLY_AUTHORIZE_REAL_PUBLISH\n"]' >/dev/null 2>&1 || fail
 stage=PIN06_RUNTIME_ENV
 for s in backend worker;do c=$(dc ps -q "$s"); [[ -n "$c" ]] || fail
  stage=PIN06_RUNTIME_ENV
  docker exec "$c" python -I -c 'import os,sys;sys.path.insert(0,"/app");from app.config import REAL_PUBLISH; assert not any(k in os.environ for k in ("PYTHONOPTIMIZE","PYTHONHOME","PYTHONPATH","PYTHONUSERBASE","PYTHONSTARTUP","PYTHONINSPECT")); assert REAL_PUBLISH is True and os.environ.get("WB_ENABLE_REAL_PUBLISH")=="I_EXPLICITLY_AUTHORIZE_REAL_PUBLISH"; assert all(k not in os.environ for k in ("WB_LIVE_CANARY_ONLY","WB_LIVE_CANARY_RELEASE_SINCE","WB_LIVE_CANARY_MODEL_ATTESTATION"))' >/dev/null 2>&1 || fail
  stage=PIN06B_SECRET_MOUNT
  secret_container "$c" || fail
 done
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
 stage=PIN12_PROJECTED_STATE
 p_after=$(settingspin project-disarm) || fail; [[ $p_after =~ ^[0-9a-f]{64}$ && $p_after != "$d" ]] || fail
 printf 'manifest_pin=%s\nprojected_disarmed_state_pin=%s\n' "$manifest_sha" "$p_after"
 stage=PIN13_VALIDATE_HASHES
 for p in "$t" "$c" "$e" "$d" "$m";do [[ $p =~ ^[0-9a-f]{64}$ ]] || fail;done
 printf 'tuple_pin=%s\nconfig_pin=%s\nenv_pin=%s\nstate_pin=%s\nmodel_pin=%s\n' "$t" "$c" "$e" "$d" "$m"
 exit 0
fi
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
stage=MAINTENANCE_DRAIN
maintenance_lock || fail
stage=PRECHECK
[[ "$(git symbolic-ref --short HEAD)" = "$oldbranch" && "$(git rev-parse HEAD)" = "$old" && "$(git rev-parse HEAD^{tree})" = "$oldtree" ]] || fail
sourceclean || fail
[[ "$(stat -c '%u:%a:%h:%F' .env)" = '0:600:1:regular file' && ! -L .env ]] || fail
[[ -z "$(git ls-files -- .env)" && "$(envsha)" = "$envpin" ]] && canary_env_file_blank || fail
# Pins are generated using the exact tuple/config functions below; no env/JSON output.
[[ "$(tuple|sha)" = "$tuplepin" && "$(cfgraw "$old")" = "$configpin" ]] || fail
otherpin=$(untouched|sha)
secret_path "$old" || fail
secretpin=$(secret_metadata)
normalpin=$(cfg "$old"|config_normal)
oldbackend=$(dc ps -q backend); oldworker=$(dc ps -q worker)
oldimage=$(docker inspect -f '{{.Image}}' "$oldbackend")
oldfront=$(dc ps -q frontend); oldfrontimage=$(docker inspect -f '{{.Image}}' "$oldfront")
[[ "$(docker image inspect -f '{{.Id}}' "$backend_image")" = "$oldimage" ]] || fail
[[ "$(docker image inspect -f '{{.Id}}' "$frontend_image")" = "$oldfrontimage" ]] || fail
oldfrontsource=$(hostsource frontend/app); oldfrontbuild=$(frontbuild "$oldfront")
[[ $oldfrontsource =~ ^[0-9a-f]{64}$ && $oldfrontbuild =~ ^[0-9a-f]{64}$ && "$(gitsource "$old" frontend/app)" = "$oldfrontsource" ]] || fail
frontsvc "$oldfrontimage" "$oldfrontsource" "$oldfrontbuild" || fail
svc backend "$oldimage" "$old" "" "$oldmodel" armed && svc worker "$oldimage" "$old" "" "$oldmodel" armed || fail
cfg "$old"|config_threads "$old" "" "$oldmodel" armed || fail
[[ "$(model_attest)" = "$modelpin" && "$(settingspin)" = "$statepin" ]] || fail
armed_statepin=$statepin
projected_disarmed_statepin=$(settingspin project-disarm)
[[ $projected_disarmed_statepin =~ ^[0-9a-f]{64}$ && "$projected_disarmed_statepin" != "$armed_statepin" ]] || fail
oldsource=$(hostsource)
[[ $oldsource =~ ^[0-9a-f]{64}$ && "$(gitsource "$old")" = "$oldsource" && "$(containersource "$oldbackend")" = "$oldsource" && "$(containersource "$oldworker")" = "$oldsource" ]] || fail
safetystate && health "$old" || fail
publication=$(pubpin); schemapin=$(schema); flagpin=$(flag_state); raw_before=$(raw_settingspin)
[[ -n "$schemapin" && "$publication" =~ ^[a-f0-9]{64}$ && "$flagpin" =~ ^(0:|1:false)$ && "$raw_before" =~ ^[a-f0-9]{64}$ ]] || fail
# Verify CPU quota only, no benchmark or request.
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
[[ "$(git rev-parse "$new^1")" = "$checkpoint_c" && "$(git rev-parse "$new^2")" = "$review_head" && "$(git rev-parse "$checkpoint_c^1")" = "$checkpoint_b" && "$(git rev-parse "$checkpoint_b^1")" = "$checkpoint_a" && "$(git rev-parse "$checkpoint_a^1")" = "$old" ]] || fail
[[ "$(git rev-parse "$review_head^{tree}")" = "$tree" ]] || fail
for pair in "$old $checkpoint_a $count_a" "$checkpoint_a $checkpoint_b $count_b" "$checkpoint_b $checkpoint_c $count_c" "$checkpoint_c $review_head $count_head" "$checkpoint_c $new $count_new" "$old $new $count_total";do
 read -r a b n <<< "$pair"; git merge-base --is-ancestor "$a" "$b" || fail
 [[ "$(git rev-list --count "$a..$b")" = "$n" ]] || fail
done
[[ "$(git rev-list --first-parent --count "$old..$new")" = 4 ]] || fail
[[ "$(git diff --name-only "$old" "$new"|sort|sha)" = "$diffpin" ]] || fail
# In addition to independently computed exact path-set hash, refuse schema,
# operational deployment scripts, credentials and unrelated locations.
git diff --name-only -z "$old" "$new" | python3 -I -c 'import sys,re
p=sys.stdin.buffer.read().split(b"\0"); assert p[-1]==b"" and len(p)>1
for path in p[:-1]:
 v=path.decode("ascii");assert re.fullmatch(r"[A-Za-z0-9._/-]+",v) and ".." not in v
 assert v in (".env.example","docker-compose.yml",".github/workflows/review-workbench.yml") or v.startswith(("backend/app/","backend/tests/","backend/native_tests/","frontend/app/","frontend/tests/","quality-eval/"))
' >/dev/null 2>&1 || fail
! git show-ref --verify --quiet "refs/heads/$newbranch" || fail
stage=IDLE_PREBUILD
idle && same_db || fail
stage=BACKUP
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup="$backup_root/combined-$stamp"
mkdir -m 700 "$backup" || fail
printf '%s\n' "$raw_before" > "$backup/raw-schedule-hash-before"
cp --preserve=mode,ownership,timestamps -- .env "$backup/env" || fail
[[ "$(stat -c '%u:%a:%h' "$backup/env")" = '0:600:1' && "$(sha256sum "$backup/env"|cut -d' ' -f1)" = "$envpin" ]] || fail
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

# Existing repository backup workflow, verified fresh stamp, no rotation.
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
env_edit inspect >/dev/null 2>&1 || fail
disarmed_envpin=$(env_edit project) || fail
rollback_configpin=$(WB_ENABLE_REAL_PUBLISH=0 cfgraw "$old") || fail
[[ $disarmed_envpin =~ ^[a-f0-9]{64}$ && $rollback_configpin =~ ^[a-f0-9]{64}$ && "$disarmed_envpin" != "$envpin" && "$rollback_configpin" != "$configpin" ]] || fail
WB_ENABLE_REAL_PUBLISH=0 cfg "$old"|config_threads "$old" "" "$oldmodel" safe || fail
[[ "$(WB_ENABLE_REAL_PUBLISH=0 cfg "$old"|config_normal)" = "$normalpin" ]] || fail
printf '%s\n' "$disarmed_envpin" "$rollback_configpin" > "$backup/env-disarm-pins"
idle && same_db || fail
rollbacktag="$backend_image:combined-rollback-$stamp"
frontrollbacktag="$frontend_image:combined-rollback-$stamp"
docker image tag "$oldimage" "$rollbacktag" >/dev/null 2>&1 || fail
[[ "$(docker image inspect -f '{{.Id}}' "$rollbacktag")" = "$oldimage" ]] || fail
docker image tag "$oldfrontimage" "$frontrollbacktag" >/dev/null 2>&1 || fail
[[ "$(docker image inspect -f '{{.Id}}' "$frontrollbacktag")" = "$oldfrontimage" ]] || fail
printf '%s\n' "$old" "$oldbranch" "$oldimage" "$oldfrontimage" "$oldfrontsource" "$oldfrontbuild" "$envpin" "$schemapin" "$publication" "$flagpin" "$statepin" "$modelpin" "$secretpin" "$otherpin" "$backup_stamp" "$manifest_sha" > "$backup/metadata"
stage=STOP_OLD_APP
# Stop after natural drain and verified backup, before changing source or tags.
# User must allow downtime through build; restricted prior runtime is never restarted by rollback.
idle && same_db && [[ "$(tuple|sha)" = "$tuplepin" && "$(model_attest)" = "$modelpin" ]] || fail
phase=stopping
dc stop -t 90 worker >/dev/null 2>&1 || fail
idle && same_db || fail
dc stop -t 90 frontend backend >/dev/null 2>&1 || fail
app_stopped && same_db && idle || fail
stage=DISARM_ENV
# Old app stopped: remove the exact authorization line atomically, before DB disarm.
env_edit disarm >/dev/null 2>&1 || fail
[[ "$(envsha)" = "$disarmed_envpin" && "$(cfgraw "$old")" = "$rollback_configpin" ]] && env_edit verify_disarmed >/dev/null 2>&1 || fail
cfg "$old"|config_threads "$old" "" "$oldmodel" safe || fail
app_stopped && same_db && idle || fail
stage=DISARM_ARCHIVE_AND_PUBLICATION
# All writers are stopped; no stale schedule writer can overwrite. Raw row stays private.
psq "SELECT value::text FROM app_settings WHERE key='automation_schedule'" > "$backup/schedule-before-disarm.json" || fail
[[ "$(stat -c '%u:%a:%h' "$backup/schedule-before-disarm.json")" = '0:600:1' ]] || fail
actual_prior=$(python3 -I -c 'import sys,hashlib,pathlib,json;p=pathlib.Path(sys.argv[1]).read_bytes();assert p.endswith(b"\n");json.loads(p);print(hashlib.sha256(p[:-1]).hexdigest())' "$backup/schedule-before-disarm.json") || fail
[[ $actual_prior =~ ^[a-f0-9]{64}$ ]] || fail
sha256sum "$backup/schedule-before-disarm.json" > "$backup/schedule-before-disarm.sha256"
[[ "$(settingspin project-disarm)" = "$projected_disarmed_statepin" ]] && idle && archive_idle && app_stopped || fail
disarm_attempted=1
# One transaction, only the one pre-existing settings row. No queue or other settings writes.
dc exec -T postgres psql -X -qAt -v ON_ERROR_STOP=1 -v oldsha="$actual_prior" -U wb_assistant -d wb_assistant > /dev/null 2>&1 <<'SQL_DISARM' || fail
BEGIN;
SET LOCAL statement_timeout='5s';
SET LOCAL lock_timeout='3s';
SELECT set_config('wb.disarm_expected_sha', :'oldsha', true);
-- Prevent a concurrent archive insert/update during the zero-job proof.
LOCK TABLE jobs IN SHARE MODE;
DO $guard$
DECLARE prior_raw json; prior jsonb; expected jsonb; post jsonb; test jsonb; row_count integer;
BEGIN
 SELECT value::jsonb INTO STRICT test FROM app_settings WHERE key='test_mode' FOR UPDATE;
 IF test IS DISTINCT FROM 'true'::jsonb THEN RAISE EXCEPTION 'TEST_REQUIRED'; END IF;
 SELECT value::json INTO STRICT prior_raw FROM app_settings WHERE key='automation_schedule' FOR UPDATE;
 prior := prior_raw::jsonb;
 IF encode(sha256(convert_to(prior_raw::text,'UTF8')),'hex') IS DISTINCT FROM current_setting('wb.disarm_expected_sha')
   OR prior->'publication_enabled' IS DISTINCT FROM 'true'::jsonb
   OR prior->'publication_markets' IS DISTINCT FROM '{"wb":true,"ozon":true,"yandex":false}'::jsonb
   OR prior->'drafts_all_history' IS DISTINCT FROM 'true'::jsonb
 THEN RAISE EXCEPTION 'ARMED_PIN_MISMATCH'; END IF;
 IF EXISTS (SELECT 1 FROM jobs WHERE kind='drafts' AND status IN ('queued','running') AND NOT cancel_requested AND COALESCE(NULLIF(result::jsonb->'archive','null'::jsonb),'false'::jsonb) IS DISTINCT FROM 'false'::jsonb) THEN RAISE EXCEPTION 'ACTIVE_ARCHIVE_JOB'; END IF;
 expected := prior || '{"publication_enabled":false,"publication_markets":{"wb":false,"ozon":false,"yandex":false},"drafts_all_history":false}'::jsonb;
 UPDATE app_settings SET value=expected WHERE key='automation_schedule';
 GET DIAGNOSTICS row_count = ROW_COUNT;
 IF row_count <> 1 THEN RAISE EXCEPTION 'ROW_COUNT'; END IF;
 SELECT value::jsonb INTO STRICT post FROM app_settings WHERE key='automation_schedule';
 IF post IS DISTINCT FROM expected OR (post-'publication_enabled'-'publication_markets'-'drafts_all_history') IS DISTINCT FROM (prior-'publication_enabled'-'publication_markets'-'drafts_all_history')
   OR (SELECT value::jsonb FROM app_settings WHERE key='test_mode') IS DISTINCT FROM 'true'::jsonb
   OR EXISTS (SELECT 1 FROM jobs WHERE kind='drafts' AND status IN ('queued','running') AND NOT cancel_requested AND COALESCE(NULLIF(result::jsonb->'archive','null'::jsonb),'false'::jsonb) IS DISTINCT FROM 'false'::jsonb)
 THEN RAISE EXCEPTION 'POST_POLICY_MISMATCH'; END IF;
END;
$guard$;
COMMIT;
SQL_DISARM
policy_variant=disarmed
statepin=$projected_disarmed_statepin
same_db && idle && app_stopped || fail
psq "SELECT value::text FROM app_settings WHERE key='automation_schedule'" > "$backup/schedule-after-disarm.json" || fail
[[ "$(stat -c '%u:%a:%h' "$backup/schedule-after-disarm.json")" = '0:600:1' ]] || fail
python3 -I - "$backup/schedule-before-disarm.json" "$backup/schedule-after-disarm.json" <<'PY_DISARM'
import json,sys
before,after=(json.load(open(p)) for p in sys.argv[1:])
assert before["publication_enabled"] is True and before["publication_markets"]=={"wb":True,"ozon":True,"yandex":False} and before["drafts_all_history"] is True
assert after=={**before,"publication_enabled":False,"publication_markets":{"wb":False,"ozon":False,"yandex":False},"drafts_all_history":False}
PY_DISARM
sha256sum "$backup/schedule-after-disarm.json" > "$backup/schedule-after-disarm.sha256"
printf '%s\n' "$armed_statepin" "$statepin" > "$backup/disarm-state-pins"
raw_disarmed=$(raw_settingspin) || fail
printf '%s\n' "$raw_disarmed" > "$backup/raw-schedule-hash-after-disarm"
echo "PUBLICATION_ENV_SCHEDULE_AND_ARCHIVE_DISARMED_TEST_RETAINED"
stage=BUILD
phase=source
git switch -c "$newbranch" "$new" >/dev/null 2>&1 || fail
[[ "$(git rev-parse HEAD)" = "$new" && "$(git rev-parse HEAD^{tree})" = "$tree" ]] && sourceclean || fail
# Full effective config differs only in release/thread/primary/magic and exact blank new backend/worker canary keys.
[[ "$(OLLAMA_MODEL="$model" WB_OLLAMA_PRIMARY_THREADS="$primary_threads" cfg "$new"|config_normal)" = "$normalpin" ]] || fail
OLLAMA_MODEL="$model" WB_OLLAMA_PRIMARY_THREADS="$primary_threads" cfg "$new"|config_threads "$new" "$primary_threads" "$model" safe || fail
prospective=$(OLLAMA_MODEL="$model" WB_OLLAMA_PRIMARY_THREADS="$primary_threads" cfgraw "$new")
disk_ok || fail
WB_RELEASE_SHA="$new" dc build backend >/dev/null 2>&1 || fail
newimage=$(docker image inspect -f '{{.Id}}' "$backend_image")
newsource=$(hostsource)
[[ "$newimage" != "$oldimage" && "$newsource" = "$backend_source_pin" && "$(gitsource "$new")" = "$newsource" && "$(imagesource "$newimage")" = "$newsource" ]] || fail
disk_ok || fail
WB_RELEASE_SHA="$new" dc build frontend >/dev/null 2>&1 || fail
newfrontimage=$(docker image inspect -f '{{.Id}}' "$frontend_image")
newfrontsource=$(hostsource frontend/app); newfrontbuild=$(imagefrontbuild "$newfrontimage")
[[ "$newfrontimage" != "$oldfrontimage" && "$newfrontsource" != "$oldfrontsource" && "$newfrontbuild" != "$oldfrontbuild" && $newfrontbuild =~ ^[0-9a-f]{64}$ ]] || fail
[[ "$newfrontsource" = "$frontend_source_pin" && "$(gitsource "$new" frontend/app)" = "$newfrontsource" && "$(imagefrontsource "$newfrontimage")" = "$newfrontsource" ]] || fail
[[ "$(untouched|sha)" = "$otherpin" && "$(envsha)" = "$disarmed_envpin" && "$(secret_metadata)" = "$secretpin" ]] && same_db && app_stopped && idle || fail
stage=CONFIG
env_edit apply >/dev/null 2>&1 && canary_env_file_blank || fail
[[ "$(cfgraw "$new")" = "$prospective" && "$(cfg "$new"|config_normal)" = "$normalpin" ]] || fail
cfg "$new"|config_threads "$new" "$primary_threads" "$model" safe || fail
idle && same_db || fail
stage=RECREATE
phase=replacing
app_stopped && same_db && idle || fail
recreate "$new" backend && recreate "$new" worker && recreatefront "$new" || fail
stage=VERIFY
svc backend "$newimage" "$new" "$primary_threads" "$model" safe && svc worker "$newimage" "$new" "$primary_threads" "$model" safe && frontsvc "$newfrontimage" "$newfrontsource" "$newfrontbuild" || fail
[[ "$(containersource "$(dc ps -q backend)")" = "$newsource" && "$(containersource "$(dc ps -q worker)")" = "$newsource" ]] || fail
router backend && router worker && [[ "$(model_attest)" = "$modelpin" ]] && health "$new" || fail
[[ "$(untouched|sha)" = "$otherpin" && "$(secret_metadata)" = "$secretpin" && "$(git rev-parse HEAD)" = "$new" && "$(git rev-parse HEAD^{tree})" = "$tree" && "$(cfgraw "$new")" = "$prospective" ]] && same_db || fail
# Recheck byte-exact authorized edit; no other secrets/config changed.
env_edit verify >/dev/null 2>&1 && canary_env_file_blank || fail
raw_after=$(raw_settingspin) || fail
[[ $raw_after =~ ^[a-f0-9]{64}$ ]] || fail
printf '%s\n' "$raw_after" > "$backup/raw-schedule-hash-after"
if [[ "$raw_disarmed" != "$raw_after" ]];then echo "NORMAL_SCHEDULER_RUNTIME_METADATA_CHANGED_POLICY_UNCHANGED";fi
phase=none
trap - EXIT INT TERM
unlock_maintenance
echo "TEST_RELEASE_OK $new $stamp $backup_stamp"
echo "MODEL_SWITCHED OWNER_RULES=same_model_separate_call INDEPENDENT_SUPERVISOR=unavailable"
echo "COMPLAINT_DISTINCT_VERIFIER_UNAVAILABLE; NO_COMPLAINT_PUBLICATION"
echo "POSTCHECK_REQUIRED_AFTER_UNLOCK; NO_MODEL_GENERATION_PERFORMED"
