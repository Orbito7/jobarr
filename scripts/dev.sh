#!/usr/bin/env bash
# Local preview: Flask API on :5050 + Vite UI on :5173 with hot reload.
# Uses config.local.yml (copy config.local.example.yml and fix the paths).
# Adapters load from its adapters_dir: `adapters` is this repo's adapters/ folder,
# which may be absent (then Jobarr runs with none).
# Does NOT start the worker (it would spend Claude usage) or poll the feed.
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f config.local.yml ] || { echo "Missing config.local.yml (see config.local.example.yml)"; exit 1; }
[ -x .venv/bin/python ] || { echo "Missing .venv (python3 -m venv .venv && .venv/bin/pip install -e . -r requirements.txt)"; exit 1; }
[ -d frontend/node_modules ] || (cd frontend && npm install)

# Runs (Prepare) need a password; locally it's "dev" unless you set one. The
# fixed secret keeps you logged in across restarts. Queued runs never start
# here because the worker isn't running.
export JOBARR_PASSWORD="${JOBARR_PASSWORD:-${JOBHUB_PASSWORD:-dev}}"
export JOBARR_SECRET="${JOBARR_SECRET:-${JOBHUB_SECRET:-local-dev-only}}"
JOBARR_CONFIG=config.local.yml .venv/bin/python -m jobarr &
api=$!
trap 'kill $api 2>/dev/null' EXIT INT TERM

cd frontend && npm run dev
