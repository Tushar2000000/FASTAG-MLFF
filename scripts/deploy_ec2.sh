#!/usr/bin/env bash
# Deploy the latest GHCR image of the `app` service on EC2.
#
# Run by GitHub Actions over SSH.
#   CHECK_ONLY=1  -> read-only preflight checks, then exit. Changes nothing.
#   otherwise     -> preflight, then pull and restart `app` only. A short-lived
#                    GHCR read token is passed on stdin, used for a single
#                    pull, and removed afterwards.
#
# Safety: this script only touches the `app` service. It never runs
# `docker compose down`, never recreates `db`, and never removes volumes or
# the ./runtime directory (uploads, evidence, OCR models).
set -euo pipefail

APP_DIR=/home/ubuntu/FASTAG-MLFF
IMAGE=ghcr.io/tushar2000000/fastag-mlff:latest
HEALTH_URL=http://localhost:8000/
HEALTH_TIMEOUT=${HEALTH_TIMEOUT:-480}
MIN_FREE_GB=${MIN_FREE_GB:-15}
CHECK_ONLY=${CHECK_ONLY:-0}

log()  { echo "[deploy $(date -u +%H:%M:%S)] $*"; }
fail() { echo "::error::$*"; exit 1; }

wait_healthy() {
  local deadline=$((SECONDS + HEALTH_TIMEOUT)) code
  while [ "$SECONDS" -lt "$deadline" ]; do
    code=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "$HEALTH_URL" || true)
    if [ "$code" = "200" ]; then return 0; fi
    sleep 5
  done
  return 1
}

cd "$APP_DIR"

# ---------------------------------------------------------------- preflight
# Everything in this section is read-only.
log "Preflight checks"
docker compose version >/dev/null || fail "docker compose is not available"

db_before=$(docker compose ps -q db)
[ -n "$db_before" ] || fail "db container is not running; refusing to deploy"
[ "$(docker inspect -f '{{.State.Running}}' "$db_before")" = "true" ] || fail "db container is not running"

git diff --quiet HEAD -- \
  || fail "server checkout has uncommitted changes to tracked files; resolve manually"

free_gb=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
[ "$free_gb" -ge "$MIN_FREE_GB" ] \
  || fail "only ${free_gb}G free on /, need at least ${MIN_FREE_GB}G to pull the image safely"

app_id=$(docker compose ps -q app || true)
code=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "$HEALTH_URL" || true)
log "db running, checkout clean, ${free_gb}G free, app HTTP ${code:-none}"

if [ "$CHECK_ONLY" = "1" ]; then
  docker compose ps
  log "Check mode: preflight passed, nothing was changed"
  exit 0
fi

# ------------------------------------------------------------------- deploy
GHCR_USER=${GHCR_USER:?GHCR_USER must be set}
IFS= read -r GHCR_TOKEN || true
[ -n "$GHCR_TOKEN" ] || fail "no GHCR token received"
trap 'docker logout ghcr.io >/dev/null 2>&1 || true' EXIT

log "Syncing deployment files from origin/main"
git fetch --quiet origin main
git merge --ff-only --quiet origin/main \
  || fail "server checkout has diverged from origin/main; resolve manually"

mkdir -p runtime/uploads runtime/processed runtime/processed_video \
         runtime/videos runtime/easyocr runtime/paddleocr

prev_image=""
if [ -n "$app_id" ]; then
  prev_image=$(docker inspect --format '{{.Image}}' "$app_id")
fi

log "Pulling $IMAGE"
echo "$GHCR_TOKEN" | docker login ghcr.io -u "$GHCR_USER" --password-stdin >/dev/null
docker compose pull app
docker logout ghcr.io >/dev/null

log "Restarting app (db untouched)"
docker compose up -d --no-deps app

log "Waiting up to ${HEALTH_TIMEOUT}s for $HEALTH_URL"
if ! wait_healthy; then
  echo "::group::app logs"; docker compose logs --tail=150 app || true; echo "::endgroup::"
  if [ -n "$prev_image" ]; then
    log "Health check failed, rolling back to previous image"
    docker tag "$prev_image" "$IMAGE"
    docker compose up -d --no-deps app
    if wait_healthy; then
      fail "new image failed health check; rolled back to previous image"
    fi
    fail "new image failed health check and rollback is also unhealthy"
  fi
  fail "new image failed health check"
fi

db_after=$(docker compose ps -q db)
[ "$db_before" = "$db_after" ] || fail "db container changed during deploy"
[ "$(docker inspect -f '{{.State.Running}}' "$db_after")" = "true" ] || fail "db is not running"

# Remove only untagged images left over by the update (never volumes).
docker image prune -f >/dev/null || true

log "Deployed $(docker inspect -f '{{index .RepoDigests 0}}' "$IMAGE" 2>/dev/null || echo "$IMAGE")"
docker compose ps
