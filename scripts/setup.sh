#!/usr/bin/env bash
# One-time setup after cloning: writes .env and creates the data folders.
# Safe to re-run: an existing .env and existing config files are left alone.
# Works under bash 3.2 (macOS).
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user, not root. The containers run as the user who runs setup." >&2
  exit 1
fi

ROOT="${JOBARR_SETUP_ROOT:-${JOBHUB_SETUP_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}}"
# Absolute path, so the values written to .env never depend on the cwd.
mkdir -p "$ROOT"
ROOT="$(cd "$ROOT" && pwd)"
case "$ROOT" in
  *"'"*)
    echo "The folder path can't contain a single quote." >&2
    exit 1
    ;;
esac
ENV_FILE="$ROOT/.env"
DATA="$ROOT/data"

# Create every folder ourselves, as this user: Docker would create a missing
# bind-mount folder owned by root, and the app could not write to it.
mkdir -p "$DATA/data" "$DATA/config" "$DATA/workspace/out" \
  "$DATA/workspace/jobs/inbox" "$DATA/claude-home" "$DATA/logs" "$DATA/secrets" "$DATA/adapters"
if [ -O "$DATA/secrets" ]; then
  chmod 700 "$DATA/secrets"
else
  echo "note: $DATA/secrets is owned by someone else (root after a compose up?); chmod it yourself." >&2
fi

for f in filters companies settings; do
  src="$ROOT/deploy/examples/$f.yml"
  dst="$DATA/config/$f.yml"
  if [ ! -e "$dst" ] && [ -f "$src" ]; then
    cp "$src" "$dst"
  fi
done

if [ -e "$ENV_FILE" ]; then
  echo ".env already exists; leaving it alone"
else
  password="${JOBARR_SETUP_PASSWORD:-${JOBHUB_SETUP_PASSWORD:-}}"
  if [ -z "$password" ]; then
    if [ -t 0 ]; then
      printf 'Choose a Jobarr password: ' >&2
      IFS= read -r -s password || password=""
      printf '\n' >&2
      printf 'Repeat it: ' >&2
      IFS= read -r -s again || again=""
      printf '\n' >&2
      if [ "$password" != "$again" ]; then
        echo "The two passwords did not match." >&2
        exit 1
      fi
    else
      IFS= read -r password || password=""
    fi
  fi
  if [ -z "$password" ]; then
    echo "The password can't be empty." >&2
    exit 1
  fi
  case "$password" in
    *"
"*)
      echo "The password can't contain a line break." >&2
      exit 1
      ;;
  esac
  case "$password" in
    *"'"*)
      echo "The password can't contain a single quote." >&2
      exit 1
      ;;
  esac

  secret_ok() {
    [ "${#1}" -eq 64 ] && case "$1" in *[!0-9a-f]*) return 1 ;; *) return 0 ;; esac
  }
  secret=""
  secret="$(python3 -c 'import secrets; print(secrets.token_hex(32))' 2>/dev/null)" || secret=""
  if ! secret_ok "$secret"; then
    secret="$(openssl rand -hex 32 2>/dev/null)" || secret=""
  fi
  if ! secret_ok "$secret"; then
    echo "Could not generate a secret." >&2
    exit 1
  fi

  tz=UTC
  tz_file="${JOBARR_SETUP_TZ_FILE:-${JOBHUB_SETUP_TZ_FILE:-/etc/timezone}}"
  localtime="${JOBARR_SETUP_LOCALTIME:-${JOBHUB_SETUP_LOCALTIME:-/etc/localtime}}"
  if [ -f "$tz_file" ]; then
    tz="$(head -n 1 "$tz_file" | tr -d '[:space:]')"
    [ -n "$tz" ] || tz=UTC
  elif [ -L "$localtime" ]; then
    # macOS has no /etc/timezone; /etc/localtime links into a zoneinfo folder.
    target="$(readlink "$localtime" 2>/dev/null)" || target=""
    case "$target" in
      */zoneinfo/?*) tz="${target#*/zoneinfo/}" ;;
    esac
  fi

  uid="$(id -u)"
  gid="$(id -g)"
  # Write beside the target and move into place, so an interrupted write never
  # leaves a truncated .env that later runs would refuse to touch.
  tmp="$(mktemp "$ROOT/.env.XXXXXX")"
  trap 'rm -f "$tmp"' EXIT
  {
    printf '%s\n' "# Written by scripts/setup.sh. Never commit this file."
    printf '%s\n' "# The old JOBHUB_ names still work in place of the JOBARR_ names."
    printf "JOBARR_PASSWORD='%s'\n" "$password"
    printf 'JOBARR_SECRET=%s\n' "$secret"
    printf 'PUID=%s\n' "$uid"
    printf 'PGID=%s\n' "$gid"
    printf 'TZ=%s\n' "$tz"
    printf "JOBARR_DATA_DIR='%s'\n" "$DATA/data"
    printf "JOBARR_CONFIG_DIR='%s'\n" "$DATA/config"
    printf "JOBARR_OUT_DIR='%s'\n" "$DATA/workspace/out"
    printf "JOBARR_JOBS_DIR='%s'\n" "$DATA/workspace/jobs"
    printf "JOBARR_CLAUDE_HOME='%s'\n" "$DATA/claude-home"
    printf "JOBARR_LOGS_DIR='%s'\n" "$DATA/logs"
    printf "JOBARR_SECRETS_DIR='%s'\n" "$DATA/secrets"
  } > "$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$ENV_FILE"
  echo "Wrote $ENV_FILE"
fi

cat <<'NEXT'

Next:
  1. docker compose -f deploy/compose.yaml --env-file .env up -d --build --remove-orphans
  2. docker compose -f deploy/compose.yaml --env-file .env exec claude-code claude
     (sign in once with /login, then /exit)
  3. Open http://localhost:5050
     To use another port, add JOBARR_PUBLISH=127.0.0.1:<port> to .env, run step 1
     again, and open that port instead.
  Step 1 also starts the worker (claude-code). It only does work after step 2 and
  once you queue a run.
  Under rootless Docker, if the app says "unable to open database file", set
  PUID=0 and PGID=0 in .env.
NEXT
