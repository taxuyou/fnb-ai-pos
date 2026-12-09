#!/usr/bin/env bash
# Capture the running API and a full SQLite test run. Use the project's Python
# environment (including pytest), Docker, and util-linux script on the host.
set -euo pipefail

base_url=${1:-http://127.0.0.1:8000}
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/pos-cli-media.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT

# Give the commands a real terminal so they emit their own ANSI styles.
capture() {
    local name=$1 command
    shift
    printf -v command '%q ' "$@"
    printf '$ %s\n' "${command% }" > "$scratch/$name.command"
    if ! env -u NO_COLOR SHELL=/bin/bash TERM=xterm-256color \
        script -qec "exec $command" /dev/null </dev/null > "$scratch/$name.stdout"; then
        cat "$scratch/$name.stdout" >&2
        return 1
    fi
}

capture walkthrough python3 scripts/demo_walkthrough.py --base-url "$base_url" --scenario 3
# The suite recreates its test schema. Use its default isolated SQLite fixture.
unset TEST_DATABASE_URL
capture tests pytest -q
mkdir -p "$root/docs/media"

docker run --rm --network host \
    -e BASE_URL="$base_url" -e NODE_PATH=/tmp/capture/node_modules \
    -v "$scratch:/capture" -v "$root/scripts:/repo/scripts:ro" -w /tmp/capture \
    mcr.microsoft.com/playwright:v1.65.0-noble sh -euc '
        apt-get update -qq
        apt-get install -y -qq fonts-noto-cjk fonts-dejavu-core fonts-naver-d2coding >/dev/null
        npm install --silent --no-audit --no-fund playwright@1.65.0 ansi-to-html@0.7.2
        node /repo/scripts/capture_cli_media.js
    '
install -m 644 "$scratch/cli-walkthrough.png" "$root/docs/media/"
if [[ -s $scratch/swagger-docs.png ]]; then
    install -m 644 "$scratch/swagger-docs.png" "$root/docs/media/"
fi
