#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
bash -n "$ROOT/scripts/check-deps.sh"
output="$(bash "$ROOT/scripts/check-deps.sh" 2>&1)" || { printf '%s\n' "$output"; exit 1; }
[[ "$output" == *'Core dependencies look available'* ]] || exit 1
printf 'Dependency check test passed\n'
