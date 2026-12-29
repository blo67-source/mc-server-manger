#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
cat > "$TMP/mock" <<'EOF'
#!/usr/bin/env bash
printf '<%s>\n' "$@"
EOF
chmod +x "$TMP/mock"
export MC_PLAYER_MANAGER="$TMP/mock"
[[ "$(bash "$ROOT/scripts/mc-players.sh" whitelist add Steve_123)" == $'<cmd>\n<whitelist add Steve_123>' ]]
[[ "$(bash "$ROOT/scripts/mc-players.sh" op Alex)" == $'<cmd>\n<op Alex>' ]]
[[ "$(bash "$ROOT/scripts/mc-players.sh" list)" == $'<cmd>\n<list>' ]]
for args in 'op ../bad' 'kick bad;stop' 'whitelist add' 'whitelist remove a' 'list extra' 'deop'; do
  # Deliberately split test words, not untrusted production inputs.
  read -r -a words <<< "$args"
  if bash "$ROOT/scripts/mc-players.sh" "${words[@]}" >/dev/null 2>&1; then echo "Accepted invalid: $args" >&2; exit 1; fi
done
printf 'Player command tests passed\n'
