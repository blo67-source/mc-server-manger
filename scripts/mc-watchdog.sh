#!/usr/bin/env bash
# Supervise a server that this watchdog started. Do not use alongside another supervisor.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
MANAGER="${MC_WATCHDOG_MANAGER:-$ROOT/scripts/mc-manager.sh}"
INTERVAL="${WATCHDOG_INTERVAL:-15}"
MAX_RESTARTS="${WATCHDOG_MAX_RESTARTS:-5}"
WINDOW="${WATCHDOG_WINDOW:-600}"
BACKOFF="${WATCHDOG_BACKOFF:-10}"
for n in "$INTERVAL" "$MAX_RESTARTS" "$WINDOW" "$BACKOFF"; do
  [[ "$n" =~ ^[0-9]+$ ]] || { echo 'Watchdog settings must be nonnegative integers' >&2; exit 2; }
done
(( INTERVAL >= 1 && INTERVAL <= 3600 && MAX_RESTARTS >= 1 && MAX_RESTARTS <= 100 && WINDOW >= 1 && BACKOFF >= 1 && BACKOFF <= 3600 )) || { echo 'Invalid watchdog limits' >&2; exit 2; }
# Do not auto-start stopped servers by default. Start once with --start.
if [[ "${1:-}" == '--start' && $# -eq 1 ]]; then
  "$MANAGER" start
elif (( $# != 0 )); then
  echo 'Usage: mc-watchdog.sh [--start]' >&2; exit 2
fi
if ! "$MANAGER" status | grep -q '^RUNNING'; then
  echo 'Server not running; refusing to supervise an intentionally stopped server' >&2
  exit 1
fi
restarts=0
window_start="$(date +%s)"
while :; do
  sleep "$INTERVAL"
  if "$MANAGER" status | grep -q '^RUNNING'; then continue; fi
  now="$(date +%s)"
  if (( now - window_start >= WINDOW )); then restarts=0; window_start="$now"; fi
  if (( restarts >= MAX_RESTARTS )); then
    echo 'Crash restart limit reached; stopping watchdog' >&2
    exit 1
  fi
  restarts=$((restarts + 1))
  echo "Server unexpectedly stopped; restart attempt $restarts/$MAX_RESTARTS" >&2
  sleep "$BACKOFF"
  "$MANAGER" start || echo 'Restart failed' >&2
done
