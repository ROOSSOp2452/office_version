#!/bin/sh
# Run only from an operator-reviewed checkout; public web requests cannot build images.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
commit=$(git rev-parse HEAD)
test -z "$(git status --porcelain --untracked-files=normal)" || { echo 'Commit or remove source changes before preparing trusted builder images.' >&2; exit 1; }
test -s desktop/update-public-key.pem || { echo 'Configure and commit the public manifest signing key first.' >&2; exit 1; }
export RELEASE_SOURCE_COMMIT="$commit"
mkdir -p build_logs
log="build_logs/prepare-$commit.log"
printf 'Preparing images sequentially. Complete log: %s\n' "$log"
for service in docver-linux-builder docver-windows-builder; do
    if ! docker compose --profile builders build "$service" >> "$log" 2>&1; then
        tail -n 80 "$log"
        exit 1
    fi
done
printf 'Builder images prepared for %s. Set RELEASE_SOURCE_COMMIT to this commit in .env, then recreate the backend and restart the worker.\n' "$commit"
