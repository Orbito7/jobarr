#!/bin/sh
# Installed as /usr/local/sbin/claude in the claude-code image, ahead of the
# real /usr/local/bin/claude on PATH. Every interactive `claude` holds a shared
# lock for its whole lifetime; the headless worker sees the lock and pauses
# ("Paused: manual session running") until the last manual session exits.
# The worker itself runs /usr/local/bin/claude directly and never locks.
exec flock -s "${JOBARR_MANUAL_LOCK:-${JOBHUB_MANUAL_LOCK:-/tmp/claude-manual.lock}}" /usr/local/bin/claude "$@"
