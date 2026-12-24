#!/usr/bin/env bash
# Switch only the two prebuilt images and queue worker, with verified backup and image-only rollback.
set -Eeuo pipefail
umask 077
cd /srv/wb-ai-assistant
exec 8>/var/lock/wb-assistant-update.lock
flock -n 8 || { echo 'STOP: another update/backup is running'; exit 1; }
release=d76cf074288ca03ca9067da5871138c299367c38
old=73986b82097acd7765d10e554d7a11eab0cac4af
candidate=candidate-d76cf074288c
api=wb-ai-assistant-backend
web=wb-ai-assistant-frontend

fail(){ printf 'STOP: %s\n' "$*" >&2; exit 1; }
dc(){ docker compose "$@"; }
cid(){ local c; c=$(dc ps --status running -q "$1") && test -n "$c" && printf '%s\n' "$c"; }
image_id(){ docker inspect --format '{{.Image}}' "$(cid "$1")"; }
schema(){ dc exec -T postgres psql -X -v ON_ERROR_STOP=1 -U wb_assistant -d wb_assistant -Atc 'SELECT version_num FROM alembic_version ORDER BY version_num'; }
heads(){ docker run --rm --network none "$1" python -m alembic heads | awk '{print $1}' | sort; }
inflight(){ dc exec -T postgres psql -X -v ON_ERROR_STOP=1 -U wb_assistant -d wb_assistant -Atc "SELECT (SELECT count(*) FROM publication_jobs WHERE status='in_flight')+(SELECT count(*) FROM actions WHERE status IN ('executing','sending'))"; }
need_space(){
  local free
  free=$(df -Pk "$1" | awk 'END {print $4}')
  [[ "$free" =~ ^[0-9]+$ ]] && (( free >= $2*1024*1024 )) || fail "need $2 GiB free at $1"
}
echo 'Validating source, running services, and staged images...'
test "$(git rev-parse HEAD)" = "$old" || fail 'unexpected checkout'
test -z "$(git status --porcelain --untracked-files=no)" || fail 'tracked changes'
git fetch --no-tags origin refs/heads/main
test "$(git rev-parse FETCH_HEAD)" = "$release" || fail 'main moved; verify the intended release'
git merge-base --is-ancestor "$old" "$release" || fail 'unexpected history'
git diff --exit-code "$old" "$release" -- docker-compose.yml backend/migrations deploy/backup-vps.sh deploy/backup_retention.py || fail 'migration/compose/backup changes require separate review'
for image in "$api:$candidate" "$web:$candidate"; do
  test "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")" = "$release" || fail "wrong staged image: $image"
done
new_api=$(docker image inspect -f '{{.Id}}' "$api:$candidate")
new_web=$(docker image inspect -f '{{.Id}}' "$web:$candidate")
old_api=$(image_id backend)
old_web=$(image_id frontend)
test "$(image_id worker)" = "$old_api" || fail 'live backend and worker images differ'
docker inspect -f '{{.Config.Image}}' "$(cid backend)" | grep -Eq '^wb-ai-assistant-backend(:latest)?$' || fail 'unexpected backend image repository'
docker inspect -f '{{.Config.Image}}' "$(cid frontend)" | grep -Eq '^wb-ai-assistant-frontend(:latest)?$' || fail 'unexpected frontend image repository'
old_rev=$(dc exec -T backend python -c "import os; print(os.environ.get('WB_RELEASE_SHA',''))")
test "$(dc exec -T worker python -c "import os; print(os.environ.get('WB_RELEASE_SHA',''))")" = "$old_rev" || fail 'live backend/worker release markers differ'
[[ -z "$old_rev" || "$old_rev" == "$old" ]] || fail 'live release marker differs from checkout'
before=$(schema)
test -n "$before" || fail 'empty database revision'
test "$(heads "$old_api")" = "$before" || fail 'live image schema does not match database'
test "$(heads "$api:$candidate")" = "$before" || fail 'new image schema differs from database; no automatic migration or rollback'
web_addr=$(dc port frontend 3000)
[[ "$web_addr" =~ ^127\.0\.0\.1:[0-9]+$ ]] || fail 'unexpected frontend address'
origin="http://$web_addr"
echo 'Checking old release health (no writes)...'
python3 deploy/check_release_health.py --origin "$origin" --expected-release "$old_rev" || fail 'existing service health not verified; no cutover'
docker_root=$(docker info --format '{{.DockerRootDir}}')
need_space /var/backups 5
need_space "$docker_root" 5
test "$(inflight)" = 0 || fail 'publication/confirmation is active; wait until completed'
stamp=$(date -u +%Y%m%dT%H%M%SZ)
docker image tag "$old_api" "$api:rollback-$stamp"
docker image tag "$old_web" "$web:rollback-$stamp"
echo "Preparing backup and retaining rollback images ($stamp)..."
WB_ASSISTANT_UPDATE_LOCK_HELD=1 bash deploy/backup-vps.sh --prepare-only "$PWD/deploy/backup_retention.py" || fail 'backup failed'
test "$(schema)" = "$before" || fail 'database revision changed during backup'
need_space "$docker_root" 5
need_space /var/backups 3
test "$(inflight)" = 0 || fail 'publication started while backing up; no cutover'
test "$(image_id backend)" = "$old_api" && test "$(image_id frontend)" = "$old_web" && test "$(image_id worker)" = "$old_api" || fail 'images changed during backup'
echo 'Switching compatible backend, frontend and worker...'
git switch --detach "$release"
activate(){
  local tag="$1" rev="$2" require_idle="$3"
  dc stop -t 90 worker || return 1
  if [[ "$require_idle" = 1 ]] && [[ "$(inflight)" != 0 ]]; then
    echo 'Active publication discovered after worker stop; refusing new images.' >&2
    return 1
  fi
  docker image tag "$api:$tag" "$api" &&
  docker image tag "$web:$tag" "$web" &&
  WB_RELEASE_SHA="$rev" dc up -d --no-deps --no-build --pull never --force-recreate --wait --wait-timeout 220 backend frontend &&
  WB_RELEASE_SHA="$rev" dc up -d --no-deps --no-build --pull never --force-recreate worker
}
if activate "$candidate" "$release" 1 &&
   test "$(image_id backend)" = "$new_api" &&
   test "$(image_id frontend)" = "$new_web" &&
   test "$(image_id worker)" = "$new_api" &&
   python3 deploy/check_release_health.py --origin "$origin" --expected-release "$release" &&
   test "$(schema)" = "$before"; then
  dc ps backend frontend worker postgres
  echo "UPDATE OK: $release"
  echo "Rollback retained: $stamp. No data restored/deleted."
else
  echo "UPDATE FAILED. Rollback images retained: $stamp" >&2
  if [[ "$(schema)" = "$before" ]] &&
     git switch --detach "$old" &&
     activate "rollback-$stamp" "$old_rev" 0 &&
     test "$(image_id backend)" = "$old_api" &&
     test "$(image_id frontend)" = "$old_web" &&
     test "$(image_id worker)" = "$old_api" &&
     python3 deploy/check_release_health.py --origin "$origin" --expected-release "$old_rev"; then
    echo 'ROLLBACK OK. No database restoration or deletion.' >&2
  else
    echo 'STOP: rollback not verified. Do not retry blindly, delete containers or restore database.' >&2
  fi
  exit 1
fi
