#!/usr/bin/env bash
# Run only in a clean, disposable Linux x86-64 environment without credentials.
set -euo pipefail
cd "$(dirname "$0")"
here=$PWD
root=$(git rev-parse --show-toplevel)
if [[ $(node --version) != v24.22.2 || $(uname -sm) != 'Linux x86_64' ]]; then
    echo 'Expected Linux x86-64 and Node v24.22.2 as the reference.' >&2
    exit 2
fi
if [[ -z "${D:-}" ]]; then D=$(mktemp -d); fi
mkdir -p "$D"
export D=$(realpath "$D")
export PYTHONPATH="$here:$here/.."
if [[ "$D/" == "$root/"* || -n "$(ls -A "$D")" ]]; then
    echo 'Use an empty data directory outside the checkout.' >&2
    exit 2
fi
printf 'Run data: %s\n' "$D"
mkdir -p "$D"/{runners,tools,public,reference,logs,outputs,browser,ui}
cd "$root"
make -j2 bloodtest bloodjs > "$D/logs/build" 2>&1
sha256sum bloodjs bloodtest > "$D/binaries"
cp benchmarks/runners/package*.json "$D/runners/"
cp benchmarks/runners/package*.json "$D/browser/"
opts=(--ignore-scripts --no-audit --no-fund)
npm ci --prefix "$D/runners" "${opts[@]}"
npm install --save-exact --prefix "$D/tools" "${opts[@]}" @oven/bun-linux-x64@1.5.0 \
    @deno/linux-x64-glibc@2.9.10 @types/node@24.19.5 bun-types@1.5.0 typescript@5.9.3
npm install --save-exact --prefix "$D/browser" "${opts[@]}" @vitest/browser-preview@5.1.2
npm install --save-exact --prefix "$D/ui" "${opts[@]}" jsdom@27.3.0
cd "$here"
python3 sources.py
python3 cli_capture.py > "$D/logs/cli-final"
node declarations.cjs > "$D/logs/types-final"
python3 runtime.py > "$D/logs/runtime-final"
python3 inventory.py > "$D/logs/inventory-final"
bash measure.sh
