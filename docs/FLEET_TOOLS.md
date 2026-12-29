# Daily backups and player controls

Complete [Linux setup](INSTALL_LINUX.md) and [fleet account setup](FLEET_ACCOUNTS.md). Stop the previous fleet UI if it already uses the same port. From the repository root, as your usual non-root Minecraft service user:

```bash
python3 scripts/mc-fleet-tools-ui.py
```

Open the same URL as the accounts dashboard (local port 8090 by default). Sign in, choose a server, and open **Server tools**.

- **Daily backups:** Operators and admins choose and save a UTC time. The schedule survives a restart. The dashboard process must be running to execute it; after downtime, it attempts one overdue backup per server, not every missed day. An interrupted backup is not automatically retried for the same scheduled slot. Check the displayed result and keep independent backups.
- **Player controls:** Admins can send whitelist, OP, kick, and list commands. A successful response means the command was sent to the console. Check the Minecraft console or logs to see the actual result.
- **Viewers:** Can see server status but cannot schedule backups or send player commands.

No systemd or cron configuration is required for this dashboard feature. Keep it private and use the same HTTPS reverse-proxy guidance as the accounts dashboard if accessing it remotely. Do not run it against your only copy of a world until tested. This entry point extends the accounts dashboard; it does not replace or secure the classic dashboard. Ping, mods, plugins and file browsing are not part of this change.

```bash
python3 -m unittest discover -s tests -p 'test_mc_fleet_tools.py' -v
```
