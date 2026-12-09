#!/usr/bin/env bash
# A failed build/health check exits before rotation; previous backups remain.
set -euo pipefail
umask 077
cd /srv/wb-ai-assistant
exec 8>/var/lock/wb-assistant-update.lock
flock -n 8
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
check_space "$docker_root" 20
if [[ -d /var/lib/containerd ]]; then check_space /var/lib/containerd 20; fi
echo "Building assistant services..."
docker compose up -d --build
python3 - <<'PY'
import json, time, urllib.request
for attempt in range(60):
    try:
        health=json.load(urllib.request.urlopen('https://assistant.blackmindworks.com/api/health',timeout=5))
        assert health['status']=='ok' and health['database']=='ok'
        assert urllib.request.urlopen('https://assistant.blackmindworks.com/',timeout=5).status==200
        break
    except Exception:
        if attempt==59: raise
        time.sleep(2)
PY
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
