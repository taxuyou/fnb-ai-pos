#!/usr/bin/env sh
# Re-create the console screenshots in docs/media (ui-*.png) from the running stack.
#
#   scripts/capture_ui_media.sh [base_url]     default: http://127.0.0.1:8000
#
# Needs Docker and a freshly seeded stack that serves the built consoles
# (`docker compose up -d --build --wait`). The browser runs in the Playwright
# image. Korean fonts and the Playwright package are installed inside that
# throwaway container; nothing is installed on the host or added to the
# repository.
set -eu

BASE_URL="${1:-http://127.0.0.1:8000}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="mcr.microsoft.com/playwright:v1.65.0-noble"

mkdir -p "$ROOT/docs/media"

docker run --rm --network host \
  -e BASE_URL="$BASE_URL" \
  -e OUT_DIR=/repo/docs/media \
  -e NODE_PATH=/tmp/capture/node_modules \
  -e HOST_OWNER="$(id -u):$(id -g)" \
  -v "$ROOT/scripts:/repo/scripts:ro" \
  -v "$ROOT/docs/media:/repo/docs/media" \
  -w /tmp/capture \
  "$IMAGE" sh -euc '
    apt-get update -qq
    apt-get install -y -qq fonts-noto-cjk fonts-dejavu-core >/dev/null
    npm install --silent --no-audit --no-fund playwright@1.65.0
    node /repo/scripts/capture_ui_media.js
    chown -R "$HOST_OWNER" "$OUT_DIR"
  '

ls -l "$ROOT/docs/media"
