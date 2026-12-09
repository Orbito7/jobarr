#!/usr/bin/env bash
# One command to know the whole workspace works: jobarr (Python tests, including the feed's,
# frontend typecheck + build), workflow/, then each adapter in adapters/
# that has a suite (its pytest, and its extension's tests + lint). Stops at the first
# failure. Never starts the worker.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
PY="$ROOT/.venv/bin/python"

# Keep pytest's SQLite temp DBs on tmpfs when available (avoids ext4 fsync stalls).
if [ -d /dev/shm ] && [ -w /dev/shm ]; then
  export TMPDIR="$(mktemp -d /dev/shm/jobarr-verify.XXXXXX)"
  trap 'rm -rf "$TMPDIR"' EXIT
fi

[ -x "$PY" ] || { echo "Missing .venv (python3 -m venv .venv && .venv/bin/pip install -e . -r requirements.txt pytest)"; exit 1; }
[ -d frontend/node_modules ] || { echo "Missing frontend/node_modules (cd frontend && npm ci)"; exit 1; }

step() { printf '\n== %s ==\n' "$1"; }

# Core tests load no adapter unless a test asks for the demo (tests/conftest.py).
step "jobarr: pytest"
"$PY" -m pytest -q

step "frontend: typecheck + build"
(cd frontend && npm run build --silent)

step "workflow: pytest"
(cd "$ROOT/workflow" && "$PY" -m pytest tests -q)

# Words from the two private lists outside the repo (see scripts/check_public.py).
step "public files: word check"
"$PY" scripts/check_public.py

# Each add-on in adapters/ that this checkout has: its pytest
# suite if it has a tests/ folder, and its extension's tests + lint if it has one.
for dir in adapters/*/; do
  [ -d "$dir" ] || continue
  name="$(basename "$dir")"
  if [ -d "$dir/tests" ]; then
    step "adapter $name: pytest"
    "$PY" -m pytest "$dir/tests" -q
  fi
  if [ -f "$dir/extension/package.json" ]; then
    [ -d "$dir/extension/node_modules" ] || { echo "Missing $dir""extension/node_modules (cd $dir""extension && npm ci)"; exit 1; }
    step "adapter $name: extension tests"
    (cd "$dir/extension" && npm test --silent)
    step "adapter $name: extension lint"
    (cd "$dir/extension" && npm run lint --silent)
  fi
done

printf '\nverify: all green\n'
