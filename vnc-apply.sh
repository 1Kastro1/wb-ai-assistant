#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd /srv/wb-ai-assistant
exec 8>/var/lock/wb-assistant-update.lock
flock -n 8
rel=ee48259963ee2c469cf9e8e6716fbdcb9dfc1660
old=$(git rev-parse HEAD)
test "$old" = 75159e979f19812dc9d2e8ee9e741c5e32e359cd
test -z "$(git status --porcelain --untracked-files=no)"
git fetch --no-tags origin refs/heads/codex/aeza-review-automation-20261222
test "$(git rev-parse FETCH_HEAD)" = "$rel"
git merge-base --is-ancestor "$old" "$rel"
git diff --exit-code "$old" "$rel" -- docker-compose.yml backend/migrations deploy/backup-vps.sh deploy/backup_retention.py

dc() { docker compose "$@"; }
cid() { local c; c=$(dc ps --status running -q "$1") && test -n "$c" && printf '%s\n' "$c"; }
image_id() { docker inspect --format '{{.Image}}' "$(cid "$1")"; }
schema() { dc exec -T postgres psql -X -v ON_ERROR_STOP=1 -U wb_assistant -d wb_assistant -Atc 'SELECT version_num FROM alembic_version ORDER BY version_num'; }
heads() { docker run --rm --network none "$1" python -m alembic heads | awk '{print $1}' | sort; }
need_space() {
  local free
  free=$(df -Pk "$1" | awk 'END {print $4}')
  if [[ ! "$free" =~ ^[0-9]+$ ]] || (( free < $2 * 1024 * 1024 )); then
    echo "STOP: need $2 GiB free at $1" >&2; return 1
  fi
}
docker_root=$(docker info --format '{{.DockerRootDir}}')
need_space /srv/wb-ai-assistant 20
need_space /var/backups 5
need_space "$docker_root" 20
if [[ -d /var/lib/containerd ]]; then need_space /var/lib/containerd 20; fi
docker inspect --format '{{.Config.Image}}' "$(cid backend)" | grep -Eq '^wb-ai-assistant-backend(:latest)?$'
docker inspect --format '{{.Config.Image}}' "$(cid frontend)" | grep -Eq '^wb-ai-assistant-frontend(:latest)?$'
old_api=$(image_id backend)
old_web=$(image_id frontend)
test "$(image_id worker)" = "$old_api"
old_rev=$(dc exec -T backend python -c "import os; print(os.environ.get('WB_RELEASE_SHA',''))")
test "$(dc exec -T worker python -c "import os; print(os.environ.get('WB_RELEASE_SHA',''))")" = "$old_rev"
before=$(schema)
test -n "$before"
test "$(heads "$old_api")" = "$before"

stamp=$(date -u +%Y%m%dT%H%M%SZ)
api=wb-ai-assistant-backend
web=wb-ai-assistant-frontend
docker image tag "$old_api" "$api:rollback-$stamp"
docker image tag "$old_web" "$web:rollback-$stamp"
candidate=candidate-ee48259963ee
new_api=$(docker image inspect -f '{{.Id}}' "$api:$candidate")
new_web=$(docker image inspect -f '{{.Id}}' "$web:$candidate")
test "$(heads "$api:$candidate")" = "$before"
need_space /var/backups 5
WB_ASSISTANT_UPDATE_LOCK_HELD=1 bash deploy/backup-vps.sh --prepare-only "$PWD/deploy/backup_retention.py"
test "$(schema)" = "$before"
git switch --detach "$rel"

activate() {
  dc stop -t 90 worker &&
  docker image tag "$api:$1" "$api" &&
  docker image tag "$web:$1" "$web" &&
  WB_RELEASE_SHA="$2" dc up -d --no-deps --no-build --pull never --force-recreate --wait --wait-timeout 220 backend frontend &&
  WB_RELEASE_SHA="$2" dc up -d --no-deps --no-build --pull never --force-recreate worker
}
if activate "$candidate" "$rel" &&
   test "$(image_id backend)" = "$new_api" &&
   test "$(image_id worker)" = "$new_api" &&
   test "$(image_id frontend)" = "$new_web" &&
   python3 deploy/check_release_health.py --expected-release "$rel" &&
   test "$(schema)" = "$before"; then
  dc ps backend worker frontend postgres
  echo "UPDATE OK: $rel"
else
  echo "UPDATE FAILED. Rollback images retained: $stamp" >&2
  if [[ "$(schema)" = "$before" ]] &&
     activate "rollback-$stamp" "$old_rev" &&
     test "$(image_id backend)" = "$old_api" &&
     test "$(image_id worker)" = "$old_api" &&
     test "$(image_id frontend)" = "$old_web" &&
     git switch --detach "$old" &&
     python3 deploy/check_release_health.py --expected-release "$old_rev"; then
    echo 'ROLLBACK OK. Database was not restored or deleted.' >&2
  else
    echo 'STOP: rollback not verified. Do not retry or remove containers.' >&2
  fi
  exit 1
fi
