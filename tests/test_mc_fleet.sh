#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf -- "$TMP"' EXIT
mkdir -p "$TMP/servers"
printf 'MC_DIR=/srv/alpha\n' > "$TMP/servers/alpha.env"
printf 'MC_DIR=/srv/beta\n' > "$TMP/servers/beta.env"
cat > "$TMP/mock-manager.sh" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$CONFIG_FILE"
printf '<%s>\n' "$@"
MOCK
export MC_FLEET_CONFIG_DIR="$TMP/servers" MC_FLEET_MANAGER="$TMP/mock-manager.sh"
output="$(bash "$ROOT/scripts/mc-fleet.sh" list)"
[[ "$output" == $'alpha\nbeta' ]] || { echo 'list failed' >&2; exit 1; }
output="$(bash "$ROOT/scripts/mc-fleet.sh" alpha cmd 'say hello world')"
[[ "$output" == "$TMP/servers/alpha.env"$'\n<cmd>\n<say hello world>' ]] || { echo 'dispatch failed' >&2; exit 1; }
if bash "$ROOT/scripts/mc-fleet.sh" '../alpha' status >/dev/null 2>&1; then echo 'Traversal accepted' >&2; exit 1; fi
if bash "$ROOT/scripts/mc-fleet.sh" missing status >/dev/null 2>&1; then echo 'Missing config accepted' >&2; exit 1; fi
ln -s alpha.env "$TMP/servers/link.env"
if bash "$ROOT/scripts/mc-fleet.sh" link status >/dev/null 2>&1; then echo 'Symlink accepted' >&2; exit 1; fi
printf 'Fleet tests passed\n'
