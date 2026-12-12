#!/usr/bin/env bash
# A failed build/health check exits before rotation; previous backups remain.
set -euo pipefail
umask 077
cd /srv/wb-ai-assistant
exec 8>/var/lock/wb-assistant-update.lock
flock -n 8
# Never silently include uncommitted tracked files in a release.
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  echo 'Tracked local changes exist; preserve/review them before updating.' >&2
  exit 1
fi
previous_revision=$(git rev-parse HEAD)
previous_api_revision=$(docker compose exec -T backend python -c "import os; print(os.environ.get('WB_RELEASE_SHA', ''))" 2>/dev/null || true)
schema_version() {
  docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U wb_assistant -d wb_assistant -Atc 'SELECT version_num FROM alembic_version ORDER BY version_num'
}
previous_schema=$(schema_version 2>/dev/null || true)
# Refuse expensive operations before a backup or build can fill the host.
check_space() {
  local path="$1" minimum="$2" available
  available=$(df -Pk "$path" | awk 'END {print $4}')
  if [[ ! "$available" =~ ^[0-9]+$ ]] || (( available < minimum * 1024 * 1024 )); then
    echo "Insufficient disk space at $path: require ${minimum} GiB free; update cancelled." >&2
    return 1
  fi
}
echo "Checking disk space before backup and build..."
check_space /srv/wb-ai-assistant 20
check_space /var/backups 5
docker_root=$(docker info --format '{{.DockerRootDir}}')
check_space "$docker_root" 20
if [[ -d /var/lib/containerd ]]; then
  check_space /var/lib/containerd 20
fi
# Capture the actual running image IDs before replacing containers.
# Preserve them under a temporary rollback tag; do not overwrite the
# previous successful rollback reference until the new release is healthy.
for service in backend frontend; do
  cid=$(docker compose ps -q "$service")
  if [[ -n "$cid" ]]; then
    old_image=$(docker inspect --format '{{.Image}}' "$cid")
    docker image tag "$old_image" "wb-ai-assistant-${service}:update-candidate-rollback"
  fi
done
echo "Preparing verified backup..."
WB_ASSISTANT_UPDATE_LOCK_HELD=1 /usr/local/sbin/wb-assistant-backup --prepare-only
stamp=$(cat /var/backups/wb-ai-assistant/latest-verified)
git pull --ff-only origin main
release=$(git rev-parse HEAD)
export WB_RELEASE_SHA="$release"
check_space "$docker_root" 20
if [[ -d /var/lib/containerd ]]; then check_space /var/lib/containerd 20; fi
echo "Building assistant services without replacing the running containers..."
docker compose build backend frontend

# Automatic image-only rollback is allowed only for a known deployed revision,
# an unchanged Compose/migration tree, and the same actual DB schema. Never
# restore a database automatically: that could lose incoming reviews/edits.
rollback_allowed=0
if [[ "$previous_api_revision" == "$previous_revision" && -n "$previous_schema" ]] &&
   git diff --quiet "$previous_revision" "$release" -- backend/migrations docker-compose.yml &&
   docker image inspect wb-ai-assistant-backend:update-candidate-rollback >/dev/null 2>&1 &&
   docker image inspect wb-ai-assistant-frontend:update-candidate-rollback >/dev/null 2>&1; then
  rollback_allowed=1
fi

if ! (docker compose stop worker && docker compose up -d --no-build &&
      python3 deploy/check_release_health.py --expected-release "$release"); then
  echo 'Release failed; verified backup and prior image tags retained.' >&2
  current_schema=$(schema_version 2>/dev/null || true)
  if [[ "$rollback_allowed" == 1 && "$current_schema" == "$previous_schema" ]]; then
    echo 'Attempting schema-compatible image-only rollback.' >&2
    if docker compose stop worker backend frontend &&
       docker image tag wb-ai-assistant-backend:update-candidate-rollback wb-ai-assistant-backend &&
       docker image tag wb-ai-assistant-frontend:update-candidate-rollback wb-ai-assistant-frontend &&
       WB_RELEASE_SHA="$previous_revision" docker compose up -d --no-build &&
       python3 deploy/check_release_health.py --expected-release "$previous_revision"; then
      echo 'Previous release restored. Source checkout remains at new revision; no data was restored or deleted.' >&2
    else
      echo 'Rollback health check failed. Operator intervention required.' >&2
    fi
  else
    echo 'Automatic rollback refused: previous release/schema compatibility not established. Use the retained backup and reviewed recovery procedure.' >&2
  fi
  exit 1
fi
test -n "$(docker compose ps --status running -q backend)"
test -n "$(docker compose ps --status running -q frontend)"
test -n "$(docker compose ps --status running -q worker)"
data_mount=$(docker volume inspect -f '{{ .Mountpoint }}' wb-ai-assistant_wb_data)
python3 /usr/local/lib/wb-ai-assistant/backup_retention.py apply \
  --stamp "$stamp" --data-backups "$data_mount/backups"

# Rotate only references explicitly managed by this updater after success.
# Never prune global cache, volumes, or arbitrary historical tags.
for service in backend frontend; do
  repo="wb-ai-assistant-${service}"
  candidate="$repo:update-candidate-rollback"
  previous="$repo:previous-verified"
  if ! docker image inspect "$candidate" >/dev/null 2>&1; then continue; fi
  obsolete=$(docker image inspect --format '{{.Id}}' "$previous" 2>/dev/null || true)
  docker image tag "$candidate" "$previous"
  docker image rm "$candidate"
  if [[ -n "$obsolete" ]]; then
    # Only an untagged image formerly managed by this updater is eligible.
    # No force: Docker also refuses removal of container-referenced images.
    tags=$(docker image inspect --format '{{len .RepoTags}}' "$obsolete" 2>/dev/null || echo unknown)
    digests=$(docker image inspect --format '{{len .RepoDigests}}' "$obsolete" 2>/dev/null || echo unknown)
    if [[ "$tags" == 0 && "$digests" == 0 ]]; then
      docker image rm "$obsolete" || echo "Retaining referenced rollback image $obsolete" >&2
    fi
  fi
done
df -h "$docker_root"
