# Development roadmap

This roadmap records requested enhancements, **not completed features**.

## P0: reliability and server management
- [x] Initial multi-server CLI dispatch using separate config files (`scripts/mc-fleet.sh`). This is **not** yet a multi-server Web UI.
- [ ] Multi-server Web UI with process, port and resource isolation.
- [ ] Reproduce and fix reported defects with regression tests.
- [ ] Crash detection and bounded automatic restart with backoff.
- [ ] Player list, whitelist and OP management with audit logging.
- [ ] Restricted file manager with path and permission checks.

## P1: integrations and monitoring
- [ ] Modrinth installation with loader/version/dependency validation.
- [ ] Plugin lifecycle management for supported loaders.
- [ ] TPS, MSPT and ping metrics with supported/unsupported indicators.
- [ ] UI-based scheduled backups with retention and restore checks.

## P2: access and deployment
- [ ] User accounts and role-based access controls.
- [ ] Docker and Docker Compose deployment with persistent volumes.
- [ ] Installable mobile PWA.

## Multi-server CLI (initial implementation)
Create `servers/alpha.env` and `servers/beta.env` based on `.env.example`. Each must have a **unique** `MC_DIR`, `BACKUP_DIR`, `SCREEN_NAME`, and (if running its own UI) `UI_PORT`; ensure Minecraft server ports in `server.properties` do not conflict. Never commit secrets in these files. The existing manager loads the selected file using `CONFIG_FILE`.

```bash
bash scripts/mc-fleet.sh list
bash scripts/mc-fleet.sh alpha status
bash scripts/mc-fleet.sh beta start
bash tests/test_mc_fleet.sh
```

Set `MC_FLEET_CONFIG_DIR` to override the default `servers/` directory. This dispatcher does not start all servers at once, enforce configuration uniqueness, or provide process supervision. Test on a non-production server before deployment.
