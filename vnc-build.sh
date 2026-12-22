#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
cd /srv/wb-ai-assistant
exec 8>/var/lock/wb-assistant-update.lock
flock -n 8
test "$(git rev-parse --short=7 HEAD)" = 75159e9
test -z "$(git status --porcelain --untracked-files=no)"
git fetch --no-tags origin refs/heads/codex/aeza-review-automation-20261222
rel=ee48259963ee2c469cf9e8e6716fbdcb9dfc1660
test "$(git rev-parse FETCH_HEAD)" = "$rel"
git merge-base --is-ancestor HEAD "$rel"
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
git archive "$rel" | tar -xf - -C "$stage"
cat > "$stage/deploy-images.yml" <<'YAML'
services:
  backend:
    image: wb-ai-assistant-backend:candidate-ee48259963ee
  frontend:
    image: wb-ai-assistant-frontend:candidate-ee48259963ee
YAML
docker compose -p wb-ai-assistant --env-file "$PWD/.env" \
  -f "$stage/docker-compose.yml" -f "$stage/deploy-images.yml" build backend frontend
echo "BUILD OK: $rel"
