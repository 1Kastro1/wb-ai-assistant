#!/usr/bin/env bash
# Source-only exact PR346 staging and controlled maintenance; run only after CI passes.
set -Eeuo pipefail
umask 077
[[ ${1:-} = --ci-green && $# -le 2 ]] || { echo "HOLD: run only after independent exact-release CI approval; optional second argument is an exact fresh backup timestamp" >&2; exit 2; }
reuse_stamp=${2:-}
APP=/srv/wb-ai-assistant
OLD=e3af9af55b633496763d6be67b018ceb70fe51b2
NEW=cbf66307b0bbe5382cf9b080215ca9b1abaa1ef1
TREE=33310e2f014949b7859c5bbb1654a6d7f8c52f80
OLDTREE=9445bd3c9f6a96c811bf9e4581a61bbbaf60b676
FALLTREE=80885c6c4687e9c440a519242afde43745f91e6b
FALLTAG=wb-ai-assistant-backend:e3-graph-0024-recovery
G23=0023_editorial_audit_receipts.py; G24=0024_editorial_evidence_fence.py
cd "$APP"; test "$(pwd -P)" = "$APP"
exec 8>/var/lock/wb-assistant-update.lock; flock -n 8 || { echo "HOLD: another assistant backup or update is still running" >&2; exit 1; }
C=(docker compose --project-name wb-ai-assistant -f "$APP/docker-compose.yml" --env-file "$APP/.env")
fail(){ printf 'HOLD: %s\n' "$1" >&2; exit 1; }
space(){ local n; n=$(df -Pk "$1" | awk 'END{print $4}'); [[ "$n" =~ ^[0-9]+$ ]] && ((n >= $2*1024*1024)) || fail "disk reserve insufficient: $1"; }
hasmem(){ awk -v n="$1" '$1=="MemAvailable:"{ok=($2>=n*1024);seen=1} END{exit !(seen&&ok)}' /proc/meminfo; }
mem(){ hasmem "$1" || fail 'RAM reserve insufficient'; }
checkdisk(){ space "$APP" 20; space "$docker_root" 20; space /var/backups 5; if [[ -d /var/lib/containerd ]]; then space /var/lib/containerd 20; fi; }
psql(){ "${C[@]}" exec -T postgres psql -X -qAt -v ON_ERROR_STOP=1 -U wb_assistant -d wb_assistant -c "$1"; }
schema(){ psql 'SELECT version_num FROM alembic_version ORDER BY version_num'; }
editor_off(){ [[ $(psql "SELECT (SELECT count(*) FROM editorial_gate_activations)+(SELECT count(*) FROM editorial_audit_receipts)+(SELECT count(*) FROM app_settings WHERE key='review-editorial-gate-v1');") = 0 ]]; }
idle(){ local count; count=$(psql "SELECT (SELECT count(*) FROM publication_jobs WHERE status='in_flight')+(SELECT count(*) FROM reviews WHERE status='publishing')+(SELECT count(*) FROM actions WHERE status='executing')+(SELECT count(*) FROM jobs WHERE kind IN ('scheduled_publication','wb_publish_send') AND status='running');") || fail 'publication state unreadable'; [[ "$count" = 0 ]] || fail 'publication is in flight; retry after settlement'; }
active(){ local id; id=$("${C[@]}" ps --status running -q "$1") || return 2; [[ -n "$id" ]]; }
# Compare effective Compose env (not printed) to current container env; revision is the sole exception.
checkenv(){ python3 - "$APP" "$@" <<'PY'
import json,subprocess,sys,os
app,release,*selected=sys.argv[1:];c=['docker','compose','--project-name','wb-ai-assistant','-f',app+'/docker-compose.yml','--env-file',app+'/.env']
env=os.environ.copy();env['WB_RELEASE_SHA']=release
cfg=json.loads(subprocess.check_output(c+['config','--format','json'],env=env)); mismatches=[]
for svc in selected or ('backend','worker','frontend','ollama','ollama-complaints','postgres'):
    cid=subprocess.check_output(c+['ps','-aq',svc],text=True).strip();assert cid and '\n' not in cid
    obj=json.loads(subprocess.check_output(['docker','inspect',cid]))[0]['Config'];labels=obj['Labels'];assert labels['com.docker.compose.project.working_dir']==app and labels['com.docker.compose.project']=='wb-ai-assistant'
    actual=dict(x.split('=',1) for x in obj['Env'] if '=' in x)
    # Models are never recreated, only their exact original containers are restarted.
    # Their complete actual immutable configuration is checked by fullenv instead.
    if svc in ('ollama','ollama-complaints'):continue
    wanted=cfg['services'][svc].get('environment',{}) or {}
    keys=[key for key,value in wanted.items() if key!='WB_RELEASE_SHA' and actual.get(key)!=str(value)]
    if svc in ('backend','worker') and actual.get('WB_RELEASE_SHA')!=release:keys.append('WB_RELEASE_SHA')
    if keys:mismatches.append((svc,sorted(set(keys))))
for svc,keys in mismatches:print(svc+': environment mismatch keys: '+', '.join(keys),file=sys.stderr)
assert not mismatches,'effective Compose environment mismatches listed by key only'
PY
}
# Hash complete effective env privately; compare ALL keys, not only Compose-declared
# values. No raw environment is written to a file or printed. Before recreating
# containers, predict the actual merged image+Compose environment and fail closed.
fullenv(){ python3 - "$APP" "$stage/env.sha256.json" "$@" <<'PY'
import hashlib,json,os,subprocess,sys
app,file,mode,rev,*selected=sys.argv[1:]; c=['docker','compose','--project-name','wb-ai-assistant','-f',app+'/docker-compose.yml','--env-file',app+'/.env']
env=os.environ.copy();env['WB_RELEASE_SHA']=rev
services=('backend','worker','frontend','ollama','ollama-complaints','postgres')
def inspect(kind,name):return json.loads(subprocess.check_output(['docker',kind,'inspect',name]))[0]
def dictionary(values):return dict(x.split('=',1) for x in values or [] if '=' in x)
def digest(values,svc):
    values=dict(values)
    if svc in ('backend','worker'):values.pop('WB_RELEASE_SHA',None)
    return hashlib.sha256(json.dumps(values,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def runtime(svc):
    cid=subprocess.check_output(c+['ps','-aq',svc],text=True).strip();assert cid and '\n' not in cid
    return inspect('container',cid)
def invariants(obj):
    h=obj['HostConfig'];c=obj['Config']
    mounts=sorted([{key:m.get(key) for key in ('Type','Name','Source','Destination','Driver','Mode','RW','Propagation')} for m in obj.get('Mounts',[])],key=lambda m:m['Destination'])
    networks=sorted(obj['NetworkSettings']['Networks'])
    state={'mounts':mounts,'networks':networks,'host':{key:h.get(key) for key in ('NetworkMode','PortBindings','RestartPolicy','Privileged','ReadonlyRootfs','SecurityOpt','CapAdd','CapDrop','LogConfig')},'config':{key:c.get(key) for key in ('User','WorkingDir','Cmd','Entrypoint')}}
    return hashlib.sha256(json.dumps(state,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def snapshot(svc,obj):
    result={'env':digest(dictionary(obj['Config']['Env']),svc),'runtime':invariants(obj)}
    if svc in ('ollama','ollama-complaints','postgres'):
        immutable={key:obj[key] for key in ('Id','Image','Config','HostConfig')}
        result['original_container']=hashlib.sha256(json.dumps(immutable,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return result
if mode=='capture':
    with open(file,'x') as out:json.dump({svc:snapshot(svc,runtime(svc)) for svc in services},out)
else:
    with open(file) as data:expected=json.load(data)
    if mode=='predict':
        tags={'backend':selected[0],'worker':selected[0],'frontend':selected[1]}
        cfg=json.loads(subprocess.check_output(c+['config','--format','json'],env=env)); mismatches=[]
        for svc in services:
            if svc in ('ollama','ollama-complaints'):continue # exact existing IDs retained, never recreated
            tag=tags.get(svc) or runtime(svc)['Image']
            values=dictionary(inspect('image',tag)['Config']['Env']); wanted=cfg['services'][svc].get('environment',{}) or {}
            values.update({key:str(value) for key,value in wanted.items()})
            actual=dictionary(runtime(svc)['Config']['Env'])
            if svc in ('backend','worker'):
                values.pop('WB_RELEASE_SHA',None);actual.pop('WB_RELEASE_SHA',None)
            if digest(values,svc)!=expected[svc]['env'] or digest(actual,svc)!=expected[svc]['env']:
                keys=sorted(key for key in values.keys()|actual.keys() if values.get(key)!=actual.get(key))
                mismatches.append((svc,keys or ['<runtime fingerprint drift>']))
        for svc,keys in mismatches:print(svc+': full environment mismatch keys: '+', '.join(keys),file=sys.stderr)
        assert not mismatches,'full effective environment mismatches listed by key only'
    elif mode=='actual':
        for svc in selected or services:assert snapshot(svc,runtime(svc))==expected[svc],f'{svc}: full environment or container invariants changed'
    else:raise ValueError('unknown environment verification mode')
PY
}
# Existing model containers are resumed, never recreated or reconfigured.
# Compare actual IDs/image IDs, complete Config/HostConfig and mounts/networks both sides.
start_models(){
  fullenv actual "$OLD" ollama ollama-complaints postgres || return 1
  "${C[@]}" start ollama || return 1
  if ((complaint)); then "${C[@]}" start ollama-complaints || return 1; fi
  fullenv actual "$OLD" ollama ollama-complaints postgres || return 1
  active ollama && active postgres || return 1
  if ((complaint)); then active ollama-complaints || return 1
  else if active ollama-complaints; then return 1; else [[ $? = 1 ]] || return 1; fi; fi
}
# Create only the three stopped app containers. Verify their actual config and
# immutable image IDs BEFORE the API can migrate or the worker can publish.
verify_stopped_images(){ local be=$1 fe=$2 svc tag cid expected actual running; shift 2
  for svc in "$@"; do
    tag=$be; [[ "$svc" = frontend ]] && tag=$fe
    cid=$("${C[@]}" ps -aq "$svc") || return 1
    expected=$(docker image inspect -f '{{.Id}}' "$tag") || return 1
    actual=$(docker inspect -f '{{.Image}}' "$cid") || return 1
    running=$(docker inspect -f '{{.State.Running}}' "$cid") || return 1
    [[ "$actual" = "$expected" && "$running" = false ]] || return 1
  done
}
create_checked(){ local rev=$1 be=$2 fe=$3
  "${C[@]}" up --no-start --no-deps --force-recreate --no-build --pull never backend frontend worker || return 1
  checkenv "$rev" && fullenv actual "$rev" && verify_stopped_images "$be" "$fe" backend worker frontend
}
start_rest(){ local rev=$1 be=$2 fe=$3
  checkenv "$rev" && fullenv actual "$rev" && verify_stopped_images "$be" "$fe" frontend worker || return 1
  "${C[@]}" start frontend && active frontend || return 1
  # Worker is intentionally last, and still verified stopped immediately before start.
  checkenv "$rev" worker && fullenv actual "$rev" worker && verify_stopped_images "$be" "$fe" worker || return 1
  "${C[@]}" start worker
}
start_api(){ local cid status i
  "${C[@]}" start backend || return 1
  cid=$("${C[@]}" ps -q backend) || return 1
  for ((i=0;i<60;i++)); do
    status=$(docker inspect -f '{{.State.Health.Status}}' "$cid") || return 1
    [[ "$status" = healthy ]] && return 0
    sleep 3
  done
  return 1
}
[[ $(git rev-parse HEAD) = "$OLD" && $(git rev-parse HEAD^{tree}) = "$OLDTREE" ]] || fail 'unexpected deployed checkout'
[[ -z $(git status --porcelain --untracked-files=no) ]] || fail 'tracked checkout not clean'
[[ $(git remote get-url origin) =~ ^(https://github\.com/1Kastro1/wb-ai-assistant(\.git)?|git@github\.com:1Kastro1/wb-ai-assistant(\.git)?)$ ]] || fail 'unexpected repository origin'
for svc in backend worker frontend postgres ollama; do active "$svc" || fail "service not running: $svc"; done
# Optional complaint model must be kept in its prior running/stopped state.
complaint=0; if active ollama-complaints; then complaint=1; else [[ $? = 1 ]] || fail 'complaint model running state unreadable'; fi
# Compose environment validation expects all configured containers to exist; stopped optional complaint model is still checked below.
oldref=$(git symbolic-ref --quiet --short HEAD || true)
[[ $(schema) = 0022 ]] || fail 'unexpected database revision'
[[ $(psql "SELECT count(*) FROM app_settings WHERE key='review-editorial-gate-v1'") = 0 ]] || fail 'editorial flag already exists; preserve current history'
env_hash=$(sha256sum .env | cut -d' ' -f1)
localaddr=$("${C[@]}" port frontend 3000); [[ "$localaddr" =~ ^127\.0\.0\.1:[0-9]+$ ]] || fail 'unexpected frontend port'
health(){ python3 deploy/check_release_health.py --origin "http://$localaddr" --expected-release "$1"; }
# This is the single known env override intentionally preserved from existing
# running containers. Never arm an inactive/mismatched/unknown authorization.
current_publish=$(python3 - "$APP" <<'PY'
import json,subprocess,sys
app=sys.argv[1]; c=['docker','compose','--project-name','wb-ai-assistant','-f',app+'/docker-compose.yml','--env-file',app+'/.env']
values=[]
for svc in ('backend','worker'):
    cid=subprocess.check_output(c+['ps','-q',svc],text=True).strip();assert cid and '\n' not in cid
    obj=json.loads(subprocess.check_output(['docker','container','inspect',cid]))[0]
    assert obj['State']['Running'] and obj['Config']['Labels']['com.docker.compose.project.working_dir']==app and obj['Config']['Labels']['com.docker.compose.project']=='wb-ai-assistant'
    env=dict(x.split('=',1) for x in obj['Config']['Env'] if '=' in x)
    values.append(env.get('WB_ENABLE_REAL_PUBLISH'))
assert values[0]==values[1] and values[0] in ('','0','I_EXPLICITLY_AUTHORIZE_REAL_PUBLISH'),'publication authorization differs or is unknown'
print(values[0])
PY
) || fail 'existing publication authorization mismatch; no changes made'
if [[ "$current_publish" = I_EXPLICITLY_AUTHORIZE_REAL_PUBLISH ]]; then
  export WB_ENABLE_REAL_PUBLISH="$current_publish"
  echo 'Preserving concordant existing publication environment (no .env change)'
fi
checkenv "$OLD" || fail 'effective runtime configuration does not match Compose'
idle
up_help=$(docker compose up --help); for flag in --no-start --force-recreate --no-deps --no-build --pull; do grep -Fq -- "$flag" <<<"$up_help" || fail 'required Compose create option unavailable'; done
# Detect the actual parser BEFORE taking the worker offline. Without the plugin,
# `docker buildx build --help` can return Docker top-level usage with status 0.
command -v timeout >/dev/null || fail 'GNU timeout unavailable'
flags_supported(){ local help=$1 flag; shift; for flag in "$@"; do grep -Eq -- "(^|[[:space:],])${flag}([[:space:]=,]|$)" <<<"$help" || return 1; done; }
if build_version=$(docker buildx version 2>/dev/null) && [[ "$build_version" =~ github\.com/docker/buildx[[:space:]]+v[0-9]+\. ]] &&
   build_help=$(docker buildx build --help 2>/dev/null) && grep -Fq 'docker buildx build' <<<"$build_help" &&
   flags_supported "$build_help" --builder --pull --load --progress --network --label --tag; then
  buildcmd=(docker buildx build --builder default --pull=false --load --progress=plain)
  if flags_supported "$build_help" --resource; then buildcmd+=(--resource memory=2g --resource memory-swap=2g --resource cpu-quota=100000 --resource cpu-period=100000); fi
  echo 'Builder: existing Buildx parser verified'
else
  build_help=$(DOCKER_BUILDKIT=0 docker build --help 2>/dev/null) || fail 'no supported existing Docker builder'
  grep -Fq 'docker build' <<<"$build_help" && flags_supported "$build_help" --memory --memory-swap --cpu-quota --cpu-period --network --pull --label --tag || fail 'legacy builder parser lacks required resource option'
  buildcmd=(env DOCKER_BUILDKIT=0 docker build --pull=false --memory=2g --memory-swap=2g --cpu-quota=100000 --cpu-period=100000)
  echo 'Builder: existing bounded legacy Docker parser verified; cached layers retained'
fi
run_build(){ timeout --signal=INT --kill-after=30s 20m "${buildcmd[@]}" "$@"; }
docker_root=$(docker info --format '{{.DockerRootDir}}'); checkdisk
# The exact PR branch is deliberately pinned; do not pull main or deploy unrelated changes.
git fetch --no-tags origin refs/pull/346/head
[[ $(git rev-parse FETCH_HEAD) = "$NEW" && $(git rev-parse "$NEW^{tree}") = "$TREE" ]] || fail 'PR head/tree changed'
git merge-base --is-ancestor "$OLD" "$NEW" || fail 'release ancestry mismatch'
git diff --quiet "$OLD" "$NEW" -- docker-compose.yml || fail 'Compose changed; separate review required'
# No secrets or untracked runtime files enter either build context.
stage=$(mktemp -d /var/tmp/wb-pr346.XXXXXXXX); git archive "$NEW" backend frontend | tar -xf - -C "$stage"
fullenv capture "$OLD"
mkdir "$stage/old" "$stage/fallback"; git archive "$OLD" backend | tar -xf - -C "$stage/old"
# Derive only the two exact migration graph files and verify the full synthetic tree.
export GIT_INDEX_FILE="$stage/fallback.index"; git read-tree "$OLD"
for m in "$G23" "$G24"; do
  path=backend/migrations/versions/$m; blob=$(git rev-parse "$NEW:$path")
  [[ $(git hash-object "$stage/$path") = "$blob" ]] || fail 'migration source mismatch'
  cp "$stage/$path" "$stage/fallback/$m"
  git update-index --add --cacheinfo 100644 "$blob" "$path"
done
[[ $(git write-tree) = "$FALLTREE" ]] || fail 'fallback source tree mismatch'; unset GIT_INDEX_FILE
( cd "$stage/fallback"; printf '%s  %s\n%s  %s\n' 2e68688f724d6b374e6ebbc9d703e717def55582551d31f0b6f2a8bc417b8ff4 "$G23" 8d23b1db6de42e86db73949dc6cc82945bc17f0a01409672074cb87f927b07f1 "$G24" | sha256sum -c - )
old_backend=$(docker inspect --format '{{.Image}}' "$("${C[@]}" ps -q backend)")
old_worker=$(docker inspect --format '{{.Image}}' "$("${C[@]}" ps -q worker)")
old_frontend=$(docker inspect --format '{{.Image}}' "$("${C[@]}" ps -q frontend)")
[[ "$old_backend" = "$old_worker" ]] || fail 'worker image differs from backend'
fullenv predict "$OLD" "$old_backend" "$old_frontend" || fail 'current runtime has nonreproducible environment overrides'
if [[ -n "$reuse_stamp" ]]; then
  # Explicitly selected backup from this same update session, never an arbitrary old one.
  stamp=$reuse_stamp
  [[ "$stamp" =~ ^[0-9]{8}T[0-9]{6}Z$ && $(cat /var/backups/wb-ai-assistant/latest-verified) = "$stamp" ]] || fail 'selected backup is not latest verified'
  python3 - "$stamp" <<'PY'
import datetime,hashlib,runpy,sys,tarfile
from pathlib import Path
stamp=sys.argv[1]; root=Path('/var/backups/wb-ai-assistant'); t=datetime.datetime.strptime(stamp,'%Y%m%dT%H%M%SZ').replace(tzinfo=datetime.timezone.utc)
now=datetime.datetime.now(datetime.timezone.utc).timestamp(); manifest=root/(stamp+'.verified.json'); sealed=manifest.lstat().st_mtime
assert 0 <= now-t.timestamp() <= 1800,'backup snapshot older than 30 minutes'
assert t.timestamp() <= sealed <= now and now-sealed <= 900,'backup seal older than 15 minutes or inconsistent'
runpy.run_path('/srv/wb-ai-assistant/deploy/backup_retention.py')['verify'](root,stamp)
# Compare config component to the unchanged current config without printing or extracting secrets.
with tarfile.open(root/(stamp+'.config.tar.gz'),'r:gz') as archive:
    for member,path in (('.env','/srv/wb-ai-assistant/.env'),('fernet.key','/etc/wb-ai-assistant/fernet.key')):
        f=archive.extractfile(member); assert f is not None
        with f,open(path,'rb') as current:assert hashlib.file_digest(f,'sha256').digest()==hashlib.file_digest(current,'sha256').digest(),'backup configuration differs'
PY
  "${C[@]}" exec -T postgres pg_restore --list < "/var/backups/wb-ai-assistant/$stamp.postgres.dump" >/dev/null
  tar -tzf "/var/backups/wb-ai-assistant/$stamp.data.tar.gz" >/dev/null
  tar -tzf "/var/backups/wb-ai-assistant/$stamp.config.tar.gz" >/dev/null
  echo "Re-verified exact fresh backup: $stamp"
else
  backup_before=$(cat /var/backups/wb-ai-assistant/latest-verified 2>/dev/null || true)
  WB_ASSISTANT_UPDATE_LOCK_HELD=1 /usr/local/sbin/wb-assistant-backup --prepare-only
  stamp=$(cat /var/backups/wb-ai-assistant/latest-verified)
  [[ "$stamp" =~ ^[0-9]{8}T[0-9]{6}Z$ && "$stamp" != "$backup_before" ]] || fail 'fresh verified backup missing'
fi
checkdisk; idle
# Verify old image runtime code matches exact old tracked source, not only env revision.
# Read the image without mounts, network or production secrets; print digest only.
manifest_py='import hashlib,pathlib,sys; p=pathlib.Path(sys.argv[1]); dirs=[p/"app",p/"migrations"]; fs=sorted([f for d in dirs for f in d.rglob("*") if f.is_file() and "__pycache__" not in f.parts and f.suffix!=".pyc"]+[p/"alembic.ini",p/"requirements.lock.txt"]); h=hashlib.sha256(); [(h.update(str(f.relative_to(p)).encode()+b"\0"),h.update(hashlib.sha256(f.read_bytes()).digest())) for f in fs]; print(h.hexdigest())'
expected_runtime=$(python3 -c "$manifest_py" "$stage/old/backend")
old_runtime=$(docker run --rm --network none --entrypoint python "$old_backend" -c "$manifest_py" /app)
[[ "$expected_runtime" = "$old_runtime" ]] || fail 'running backend source differs from exact old tree'
old_layers=$(docker image inspect -f '{{json .RootFS.Layers}}' "$old_backend")
if docker image inspect "$FALLTAG" >/dev/null 2>&1; then fail 'fallback tag already exists; inspect prior attempt'; fi
# A previous aborted attempt may have kept these tags; reuse only exact same IDs.
# Never overwrite or remove any existing rollback tag.
for svc in backend frontend; do
  tag="wb-ai-assistant-$svc:rollback-e3af9af55"; expected=$old_backend; [[ "$svc" = frontend ]] && expected=$old_frontend
  if existing=$(docker image inspect -f '{{.Id}}' "$tag" 2>/dev/null); then
    [[ "$existing" = "$expected" ]] || fail 'rollback tag belongs to another immutable image; preserve it'
  else
    docker image tag "$expected" "$tag"
  fi
  [[ $(docker image inspect -f '{{.Id}}' "$tag") = "$expected" ]] || fail 'rollback tag verification failed'
done
paused=0; switched=0; done_ok=0; fallback_ready=0
recover(){ local rc=$? ver; trap - EXIT INT TERM HUP; set +e; if ((done_ok)); then return; fi
  if ((paused)); then
    # Stop any candidate database writers FIRST; a migration can commit while
    # an earlier transaction snapshot still reports the old schema.
    if ((switched)); then
      "${C[@]}" stop -t 90 worker frontend backend >/dev/null 2>&1 || { echo 'HOLD: could not quiesce candidate writers' >&2; exit 1; }
      running=$("${C[@]}" ps --status running -q worker backend) || { echo 'HOLD: candidate state unreadable' >&2; exit 1; }
      [[ -z "$running" ]] || { echo 'HOLD: candidate writers still active' >&2; exit 1; }
    fi
    ver=$(schema 2>/dev/null)
    if [[ "$ver" = 0022 && $(psql "SELECT (to_regclass('editorial_gate_activations') IS NULL AND to_regclass('editorial_audit_receipts') IS NULL)::int;") = 1 ]]; then
      if ((switched)); then
        docker image tag "$old_backend" wb-ai-assistant-backend && docker image tag "$old_frontend" wb-ai-assistant-frontend || { echo 'HOLD: rollback image tag failed' >&2; exit 1; }
        if [[ -n "$oldref" ]]; then git checkout "$oldref" >/dev/null 2>&1; else git checkout --detach "$OLD" >/dev/null 2>&1; fi
        [[ $(git rev-parse HEAD) = "$OLD" ]] || { echo 'HOLD: rollback checkout failed' >&2; exit 1; }
        export WB_RELEASE_SHA="$OLD"
        start_models >/dev/null || { echo 'HOLD: model identity/configuration mismatch' >&2; exit 1; }
        create_checked "$OLD" "$old_backend" "$old_frontend" && start_api && start_rest "$OLD" "$old_backend" "$old_frontend" >/dev/null || { echo 'HOLD: rollback service recreation failed' >&2; exit 1; }
      else
        start_models >/dev/null || { echo 'HOLD: original model identity/configuration or restart failed' >&2; exit 1; }
        fullenv actual "$OLD" && "${C[@]}" start backend frontend worker >/dev/null || { echo 'HOLD: original services did not restart' >&2; exit 1; }
      fi
      health "$OLD" >/dev/null && echo 'Original release restarted; no data restored.' || echo 'HOLD: original release needs operator health check.' >&2
    elif [[ "$ver" = 0024 && "$fallback_ready" = 1 ]] && editor_off; then
      # Tested e3 code + exact migration graph on ALREADY-0024; never 0023.
      idle
      [[ $(sha256sum .env | cut -d' ' -f1) = "$env_hash" ]] || { echo 'HOLD: configuration changed; no fallback' >&2; exit 1; }
      docker image tag "$FALLTAG" wb-ai-assistant-backend && docker image tag "$old_frontend" wb-ai-assistant-frontend || { echo 'HOLD: fallback tag failed' >&2; exit 1; }
      export WB_RELEASE_SHA="$OLD"
      if start_models >/dev/null &&
         create_checked "$OLD" "$FALLTAG" "$old_frontend" && start_api && [[ $(schema) = 0024 ]] && editor_off && checkenv "$OLD" backend && fullenv actual "$OLD" backend &&
         start_rest "$OLD" "$FALLTAG" "$old_frontend" >/dev/null && checkenv "$OLD" && fullenv actual "$OLD" && health "$OLD"; then
        echo "RECOVERED: old runtime + exact graph $FALLTREE on preserved schema0024. Source checkout remains $NEW. Future updates require reviewed forward recovery; no DB restored." >&2
      else
        "${C[@]}" stop -t 90 worker frontend backend >/dev/null 2>&1
        echo 'HOLD: graph-only fallback failed; keep DB/schema and receipts. No restore/downgrade.' >&2
      fi
    else
      # Partial, unknown or activated new schema cannot use the old runtime.
      "${C[@]}" stop -t 90 worker frontend backend >/dev/null 2>&1
      echo 'HOLD: unsupported recovery state; preserve schema and all history. Never restore/downgrade; reviewed forward recovery required.' >&2
    fi
  fi
  echo "Stage retained: $stage" >&2; exit "$((rc==0?1:rc))"
}
trap recover EXIT; trap 'exit 130' INT; trap 'exit 143' TERM; trap 'exit 129' HUP
# Pause automatic publication, then freeze manual publication before switching.
paused=1
"${C[@]}" stop -t 90 worker
idle
fullenv actual "$OLD" ollama ollama-complaints postgres || fail 'original model/container configuration changed'
"${C[@]}" stop -t 90 ollama; if ((complaint)); then "${C[@]}" stop -t 90 ollama-complaints; fi
fullenv actual "$OLD" ollama ollama-complaints postgres || fail 'original model/container identity changed after stop'
# Keep old website reachable during build if RAM permits; stop it
# before staging switch to prevent concurrent manual sends and DB writers.
if ! hasmem 4096; then "${C[@]}" stop -t 90 frontend backend; idle; fi
checkdisk; mem 4096
# Use ordinary cache-aware BuildKit exactly once per service; never prune or pull a newer base deliberately.
for svc in backend frontend; do
  checkdisk; mem 4096
  run_build --label "org.opencontainers.image.revision=$NEW" --label "io.blackmindworks.git-tree=$TREE" -t "wb-ai-assistant-$svc:release-cbf66307" "$stage/$svc"
  [[ $(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "wb-ai-assistant-$svc:release-cbf66307") = "$NEW" && $(docker image inspect -f '{{index .Config.Labels "io.blackmindworks.git-tree"}}' "wb-ai-assistant-$svc:release-cbf66307") = "$TREE" ]] || fail 'candidate image revision/tree mismatch'
done
# Tiny graph-only fallback from the exact validated local image. No package install or new runtime code.
printf 'FROM wb-ai-assistant-backend:rollback-e3af9af55\nCOPY %s %s /app/migrations/versions/\n' "$G23" "$G24" > "$stage/fallback/Dockerfile"
run_build --network none --label "org.opencontainers.image.revision=$OLD" --label "io.blackmindworks.git-tree=$FALLTREE" --label 'io.blackmindworks.recovery-mode=e3-graph-only-already-0024' -t "$FALLTAG" "$stage/fallback"
# Exact old layers plus one COPY layer; verify runtime environment and graph bytes.
python3 - "$old_backend" "$FALLTAG" "$FALLTREE" "$OLD" <<'PY'
import json,subprocess,sys
old,new,tree,revision=sys.argv[1:];a,b=json.loads(subprocess.check_output(['docker','inspect',old,new]));oldlayers=a['RootFS']['Layers'];newlayers=b['RootFS']['Layers'];assert newlayers[:-1]==oldlayers and len(newlayers)==len(oldlayers)+1
for key in ('User','Env','Cmd','Entrypoint','WorkingDir'):assert a['Config'].get(key)==b['Config'].get(key)
assert b['Config']['Labels']['io.blackmindworks.git-tree']==tree and b['Config']['Labels']['org.opencontainers.image.revision']==revision
PY
[[ $(docker image inspect -f '{{json .RootFS.Layers}}' "$old_backend") = "$old_layers" ]] || fail 'old image layer identity changed'
actual_graph=$(docker run --rm --network none --entrypoint sha256sum "$FALLTAG" "/app/migrations/versions/$G23" "/app/migrations/versions/$G24")
[[ "$actual_graph" = "2e68688f724d6b374e6ebbc9d703e717def55582551d31f0b6f2a8bc417b8ff4  /app/migrations/versions/$G23"$'\n'"8d23b1db6de42e86db73949dc6cc82945bc17f0a01409672074cb87f927b07f1  /app/migrations/versions/$G24" ]] || fail 'fallback graph bytes mismatch'
fullenv predict "$NEW" wb-ai-assistant-backend:release-cbf66307 wb-ai-assistant-frontend:release-cbf66307 || fail 'candidate would change effective environment'
fullenv predict "$OLD" "$FALLTAG" "$old_frontend" || fail 'fallback would change effective environment'
fallback_ready=1
space "$docker_root" 5; space "$APP" 5
# Offline smoke; never mount production secrets/data or call a provider.
docker run --rm --network none --entrypoint python wb-ai-assistant-backend:release-cbf66307 -c 'import torch,vosk; assert torch.version.cuda is None'
docker run --rm --network none --entrypoint sh wb-ai-assistant-frontend:release-cbf66307 -c 'test -s /app/.next/BUILD_ID'
"${C[@]}" stop -t 90 frontend backend
idle; [[ $(schema) = 0022 ]] || fail 'database revision changed before switch'
[[ $(sha256sum .env | cut -d' ' -f1) = "$env_hash" ]] || fail 'runtime .env changed during build'
switched=1
git checkout --detach "$NEW"
[[ $(git rev-parse HEAD) = "$NEW" ]] || fail 'checkout failed'
export WB_RELEASE_SHA="$NEW"
for svc in backend frontend; do docker image tag "wb-ai-assistant-$svc:release-cbf66307" "wb-ai-assistant-$svc"; done
start_models || fail 'original model/container identity or restart failed'
# Start API first, migrate and verify the exact additive revision before worker is started.
create_checked "$NEW" wb-ai-assistant-backend:release-cbf66307 wb-ai-assistant-frontend:release-cbf66307 || fail 'stopped candidate configuration/image mismatch'
start_api || fail 'candidate API health failed'
[[ $(schema) = 0024 ]] || fail 'new schema did not reach expected revision'
editor_off || fail 'unexpected editorial setting/history; preserve all settings and hold'
checkenv "$NEW" backend && fullenv actual "$NEW" backend || fail 'candidate backend environment mismatch'
start_rest "$NEW" wb-ai-assistant-backend:release-cbf66307 wb-ai-assistant-frontend:release-cbf66307 || fail 'verified worker startup failed'
checkenv "$NEW" && fullenv actual "$NEW" || fail 'runtime configuration changed'
health "$NEW"
done_ok=1
printf 'Verified release %s; backup %s; rollback images preserved.\n' "$NEW" "$stamp"
