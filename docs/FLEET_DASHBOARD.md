# Fleet dashboard: Mods and Plugins

Complete [fleet account setup](FLEET_ACCOUNTS.md). Stop any dashboard already using the same port, then run from the repository root as the usual non-root Minecraft service user:

```bash
python3 scripts/mc-dashboard.py
```

Open the account dashboard on local port 8090 by default. Sign in as an admin. The sidebar has Overview, Mods and Plugins. Pick a named server and use the tabs to view, upload, toggle or remove add-ons. Server controls and scheduled backups remain in Overview. Use a disposable test world first.

- Each server config needs a distinct literal absolute `MC_DIR` and a loader recorded in the server state or a literal `SERVER_TYPE`. Do not start the dashboard with a shared `MC_DIR` override. Keep configurations and server folders writable only by trusted local service users.
- Mods supports Fabric, Quilt, Forge and NeoForge. Modrinth installs use the configured loader and the Minecraft version you enter; dependencies are not installed automatically. Plugins supports local JAR uploads for Paper, Purpur and Folia. A valid JAR is not proof of compatibility or trust. Review add-ons before installing.
- Stop the selected server before any changes, and don't start it from another console while changes are running. Local upload is limited to 24 MiB and never overwrites a JAR. If a reverse proxy is used, set its upload limit appropriately and keep HTTPS and the exact dashboard origin configured.
- No charts or fabricated telemetry were added. This command is an extension of the account dashboard, not a replacement for the classic single-server panel.
