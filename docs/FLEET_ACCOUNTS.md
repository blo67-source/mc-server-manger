# Fleet dashboard with user accounts

First complete [Linux setup](INSTALL_LINUX.md) and configure one or more named servers as shown in [Fleet UI](FLEET_UI.md). Run both commands as the same non-root Linux user, from the repository root:

```bash
python3 scripts/mc-accounts.py add Owner admin
python3 scripts/mc-fleet-accounts-ui.py
```

Open `<scrubbed-url-domain> locally. Sign in with the account you just created. Stop the older fleet dashboard first if it already uses that port. Add more accounts with the same CLI (`viewer`, `operator`, or `admin`). Viewers see status. Operators and admins can start, stop, restart, and create on-demand backups. Account creation and removal remain local CLI operations. Sessions expire, and deleting an account invalidates its sessions. Roles currently apply to every configured server, not per-server.

This is an alternative fleet entry point, not a replacement for the legacy dashboard. Do not expose the legacy token-based or unauthenticated dashboard alongside it if you need account restrictions. For remote use, place it behind an HTTPS reverse proxy that passes the browser's Origin header unmodified, and set `FLEET_UI_ORIGIN` to the exact HTTPS origin (no trailing slash). Keep the backend on loopback, the account database outside Minecraft directories, and access private. The PWA stores an offline notice only, never account or API data. Check mobile installation on your target browser.

```bash
python3 -m unittest discover -s tests -p 'test_mc_fleet_accounts.py' -v
```

The tests use a temporary account store and mock the Minecraft command runner. Live player ping, scheduled backups from the UI, and full integration with the classic dashboard are not included.
