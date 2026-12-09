#!/usr/bin/env sh
# Re-create docs/media (screenshots and GIFs) from the running demo console.
#
#   scripts/capture_demo_media.sh [base_url]     default: http://127.0.0.1:8000
#
# Needs Docker and a running server (for example `docker compose up -d`).
# The browser runs in the Playwright image. Korean fonts, the Playwright
# package and Pillow are installed inside that throwaway container, so the
# first run downloads them; nothing is installed on the host or added to
# the repository.
set -eu

BASE_URL="${1:-http://127.0.0.1:8000}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="mcr.microsoft.com/playwright:v1.65.0-noble"

mkdir -p "$ROOT/docs/media"

docker run --rm --network host \
  -e BASE_URL="$BASE_URL" \
  -e OUT_DIR=/repo/docs/media \
  -e FRAMES_DIR=/tmp/capture/frames \
  -e NODE_PATH=/tmp/capture/node_modules \
  -e HOST_OWNER="$(id -u):$(id -g)" \
  -v "$ROOT/scripts:/repo/scripts:ro" \
  -v "$ROOT/docs/media:/repo/docs/media" \
  -w /tmp/capture \
  "$IMAGE" sh -euc '
    apt-get update -qq
    apt-get install -y -qq fonts-noto-cjk fonts-dejavu-core python3-pil >/dev/null
    npm install --silent --no-audit --no-fund playwright@1.65.0
    node /repo/scripts/capture_demo_media.js
    python3 /repo/scripts/make_demo_gif.py --frames "$FRAMES_DIR" --out "$OUT_DIR"
    chown -R "$HOST_OWNER" "$OUT_DIR"
  '

ls -l "$ROOT/docs/media"
