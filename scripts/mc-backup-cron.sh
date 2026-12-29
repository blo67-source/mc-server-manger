#!/usr/bin/env bash
# Print a safe cron entry for the selected named server; never edit crontab implicitly.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if (( $# != 3 )); then echo 'Usage: mc-backup-cron.sh <server-id> <hour 0-23> <minute 0-59>' >&2; exit 2; fi
id="$1"; hour="$2"; minute="$3"
[[ "$id" =~ ^[A-Za-z0-9][A-Za-z0-9_-]*$ && "$hour" =~ ^([0-9]|1[0-9]|2[0-3])$ && "$minute" =~ ^([0-9]|[1-5][0-9])$ ]] || { echo 'Invalid server or time' >&2; exit 2; }
# Reject unsafe paths; cron syntax is sensitive to whitespace, percent and metacharacters.
[[ "$ROOT" =~ ^/[A-Za-z0-9_./-]+$ ]] || { echo 'Repository path must not contain spaces or cron metacharacters' >&2; exit 2; }
printf '%s %s * * * /usr/bin/env bash %s/scripts/mc-fleet.sh %s backup\n' "$minute" "$hour" "$ROOT" "$id"
