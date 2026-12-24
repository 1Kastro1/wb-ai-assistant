#!/usr/bin/env bash
# Build the vetted revision without replacing any running service.
set -Eeuo pipefail
umask 077
trap 'rc=$?; echo "BUILD FAILED (line $LINENO, exit $rc). Site not switched." >&2; exit "$rc"' ERR
cd /srv/wb-ai-assistant
exec 8>/var/lock/wb-assistant-update.lock
flock -n 8 || { echo 'STOP: another update/backup is running'; exit 1; }
release=d76cf074288ca03ca9067da5871138c299367c38
old=73986b82097acd7765d10e554d7a11eab0cac4af
tag=candidate-d76cf074288c
api=wb-ai-assistant-backend
web=wb-ai-assistant-frontend

need_space() {
  local free
  free=$(df -Pk "$1" | awk 'END {print $4}')
  if [[ ! "$free" =~ ^[0-9]+$ ]] || (( free < $2*1024*1024 )); then
    echo "STOP: need $2 GiB free at $1" >&2
    return 1
  fi
}
echo 'Checking current source and disk...'
test "$(git rev-parse HEAD)" = "$old"
test -z "$(git status --porcelain --untracked-files=no)"
docker_root=$(docker info --format '{{.DockerRootDir}}')
need_space /srv/wb-ai-assistant 20
need_space /var/backups 5
need_space "$docker_root" 20
if [[ -d /var/lib/containerd ]]; then need_space /var/lib/containerd 20; fi
git fetch --no-tags origin refs/heads/main
test "$(git rev-parse FETCH_HEAD)" = "$release"
git merge-base --is-ancestor "$old" "$release"
git diff --exit-code "$old" "$release" -- docker-compose.yml backend/migrations deploy/backup-vps.sh deploy/backup_retention.py
stage=$(mktemp -d /tmp/wb-assistant-build.XXXXXX)
trap 'rm -rf -- "$stage"' EXIT
git archive "$release" | tar -x -C "$stage"
echo 'Building backend image (site remains online)...'
docker build --label "org.opencontainers.image.revision=$release" -t "$api:$tag" "$stage/backend"
need_space "$docker_root" 8
echo 'Building frontend image...'
docker build --label "org.opencontainers.image.revision=$release" -t "$web:$tag" "$stage/frontend"
need_space "$docker_root" 5
for image in "$api:$tag" "$web:$tag"; do
  test "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")" = "$release"
  docker image inspect -f '{{.Id}}' "$image"
done
test "$(git rev-parse HEAD)" = "$old"
echo "BUILD OK: $release"
echo 'No running container was stopped or replaced.'
