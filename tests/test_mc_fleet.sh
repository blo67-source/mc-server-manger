#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf -- "$TMP"' EXIT
mkdir -p "$TMP/servers/directory.env"
printf 'MC_DIR=/srv/alpha\n' > "$TMP/servers/alpha.env"
printf 'MC_DIR=/srv/beta\n' > "$TMP/servers/beta.env"
printf 'MC_DIR=/srv/list\n' > "$TMP/servers/list.env"
ln -s alpha.env "$TMP/servers/link.env"
cat > "$TMP/mock-manager.sh" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$CONFIG_FILE"
printf '<%s>\n' "$@"
MOCK
export MC_FLEET_CONFIG_DIR="$TMP/servers" MC_FLEET_MANAGER="$TMP/mock-manager.sh" LC_ALL=C
output="$(bash "$ROOT/scripts/mc-fleet.sh" list)"
[[ "$output" == $'alpha\nbeta\nlist' ]] || { echo 'list failed' >&2; exit 1; }
output="$(bash "$ROOT/scripts/mc-fleet.sh" list status)"
[[ "$output" == "$TMP/servers/list.env"$'\n<status>' ]] || { echo 'named list dispatch failed' >&2; exit 1; }
output="$(bash "$ROOT/scripts/mc-fleet.sh" alpha cmd 'say hello world')"
[[ "$output" == "$TMP/servers/alpha.env"$'\n<cmd>\n<say hello world>' ]] || { echo 'dispatch failed' >&2; exit 1; }
for bad in '../alpha' missing link directory; do
  if bash "$ROOT/scripts/mc-fleet.sh" "$bad" status >/dev/null 2>&1; then
    printf 'Invalid server accepted: %s\n' "$bad" >&2; exit 1
  fi
done
printf 'Fleet tests passed\n'
