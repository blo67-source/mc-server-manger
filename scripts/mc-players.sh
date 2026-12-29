#!/usr/bin/env bash
# Validated player administration via the existing server console.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
MANAGER="${MC_PLAYER_MANAGER:-$ROOT/scripts/mc-manager.sh}"
usage() { echo 'Usage: mc-players.sh list | whitelist <on|off|list|add|remove> [player] | op <player> | deop <player> | kick <player>' >&2; exit 2; }
(( $# > 0 )) || usage
case "$1" in
  list) (( $# == 1 )) || usage; command_text='list' ;;
  whitelist)
    (( $# >= 2 )) || usage
    case "$2" in
      on|off|list) (( $# == 2 )) || usage; command_text="whitelist $2" ;;
      add|remove) (( $# == 3 )) || usage; [[ "$3" =~ ^[A-Za-z0-9_]{3,16}$ ]] || usage; command_text="whitelist $2 $3" ;;
      *) usage ;;
    esac ;;
  op|deop|kick)
    (( $# == 2 )) || usage
    [[ "$2" =~ ^[A-Za-z0-9_]{3,16}$ ]] || usage
    command_text="$1 $2" ;;
  *) usage ;;
esac
exec "$MANAGER" cmd "$command_text"
