# Test checklist before production deployment

**Never test destructive actions on your only Minecraft world.** Use disposable server directories, separate ports and an independent backup. Do not merge a failing PR or expose management interfaces publicly.

## Automated checks
Run from the repository root:
```bash
bash -n scripts/mc-manager.sh scripts/mc-fleet.sh scripts/mc-players.sh scripts/mc-watchdog.sh scripts/mc-backup-cron.sh scripts/check-deps.sh
python3 -m compileall -q scripts
bash tests/test_mc_manager.sh
bash tests/test_mc_fleet.sh
bash tests/test_mc_players.sh
python3 -m unittest discover -s tests -p 'test_mc_*.py' -v
```

## Manual smoke tests
- [ ] Dependency checker succeeds on the target distro.
- [ ] Server installs with the selected loader and compatible Java version.
- [ ] Start, status, logs, stop and restart work.
- [ ] Two servers have separate paths, screen names and ports and run concurrently.
- [ ] A disposable backup can be restored after stopping the server.
- [ ] Whitelist/OP actions are only available to trusted operators.
- [ ] Modrinth downloads are compatible with loader/version and dependencies are reviewed.
- [ ] Plugin changes are tested on a disposable Paper/Purpur/Folia server.
- [ ] Watchdog restart limits and deliberate-stop behaviour are understood.
- [ ] Docker volumes persist after container recreation; no exposed unauthenticated dashboard.
- [ ] PWA can install over HTTPS and does not cache credentials or API data.
- [ ] Invalid tokens, cross-origin requests, bad filenames and path traversal attempts are rejected.
- [ ] Confirm TPS/MSPT show unavailable when no supported metrics exist. Player ping is not yet implemented.

## Accounts foundation
`python3 scripts/mc-accounts.py add Steve admin` creates a local account record with a salted PBKDF2 password hash. `list`, `remove` and `check` are available. The default database is `~/.config/mc-server-manger/accounts.json` and is written with mode 0600. **This is only a CLI foundation: neither web UI uses these accounts for login yet.** The existing shared tokens remain the actual web authentication. Do not claim RBAC protects HTTP endpoints until integrated and tested. Keep the database outside any public directory.

## Report failures
Include distro and version, Python/Java versions, server loader and Minecraft version, exact command, sanitized error output, and expected vs actual behaviour. Remove tokens, public IPs, player identities and other secrets before sharing logs.
