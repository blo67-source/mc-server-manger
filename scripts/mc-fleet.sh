#!/usr/bin/env bash
# Dispatch existing manager commands to named, independently configured servers.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="${MC_FLEET_CONFIG_DIR:-$ROOT/servers}"
MANAGER="${MC_FLEET_MANAGER:-$ROOT/scripts/mc-manager.sh}"
usage() {
  printf 'Usage: %s list | <server-id> <manager-command> [args...]\n' "$0" >&2
  printf 'Put one <server-id>.env file per server in %s\n' "$CONFIG_DIR" >&2
}
if (( $# == 0 )); then usage; exit 2; fi
if [[ "$1" == list ]]; then
  if (( $# != 1 )); then usage; exit 2; fi
  if [[ ! -d "$CONFIG_DIR" ]]; then exit 0; fi
  shopt -s nullglob
  for file in "$CONFIG_DIR"/*.env; do
    name="${file##*/}"; name="${name%.env}"
    [[ "$name" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]] && printf '%s\n' "$name"
  done
  exit 0
fi
id="$1"; shift
if [[ ! "$id" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]] || (( $# == 0 )); then
  usage; exit 2
fi
if [[ ! -d "$CONFIG_DIR" ]]; then echo 'Server configuration directory missing' >&2; exit 1; fi
# Reject symlinks and require a regular configuration file.
config="$CONFIG_DIR/$id.env"
if [[ ! -f "$config" || -L "$config" ]]; then
  printf 'Unknown server: %s\n' "$id" >&2; exit 1
fi
if [[ ! -f "$MANAGER" ]]; then echo 'Manager script missing' >&2; exit 1; fi
# CONFIG_FILE is understood by the existing manager. Do not source configs here.
exec env CONFIG_FILE="$config" bash "$MANAGER" "$@"
