#!/usr/bin/env bash
# Read-only dependency check. No root privileges, installs or network access.
set -u
missing=0
check() {
  if command -v "$1" >/dev/null 2>&1; then
    printf '[OK]      %s\n' "$1"
  else
    printf '[MISSING] %s\n' "$1"
    missing=1
  fi
}
printf 'Minecraft Server Manager dependency check\n'
for cmd in bash python3 screen tar find sort pgrep ps flock; do check "$cmd"; done
printf '\nOptional tools:\n'
for cmd in java curl sha256sum unzip systemctl docker; do
  if command -v "$cmd" >/dev/null 2>&1; then printf '[FOUND]   %s\n' "$cmd"; else printf '[OPTIONAL] %s\n' "$cmd"; fi
done
if command -v python3 >/dev/null 2>&1; then
  python3 -c 'import sys; print("Python:", sys.version.split()[0]); sys.exit(0 if sys.version_info >= (3,9) else 1)' || { echo 'Python 3.9+ required' >&2; missing=1; }
fi
if command -v bash >/dev/null 2>&1; then
  bash -c '(( BASH_VERSINFO[0] >= 4 ))' || { echo 'Bash 4+ required' >&2; missing=1; }
fi
if (( missing )); then
  echo 'Install the missing tools using the commands in docs/INSTALL_LINUX.md.' >&2
  exit 1
fi
printf '\nCore dependencies look available. Java is required for Java-based servers, but not Pumpkin.\n'
