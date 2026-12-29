# Experimental mobile fleet dashboard and PWA

Start with private per-server configs in `servers/*.env` (distinct directories, ports and screen names). Set a strong `FLEET_UI_TOKEN` (at least 20 characters), then run `python3 scripts/mc-fleet-ui.py`. Open `<scrubbed-url-domain> and enter the token. The dashboard lists configured servers and provides start/stop/restart actions. It is a separate companion interface, not integrated into `mc-ui.py`.

The PWA manifest and service worker allow installation where the browser permits it. The service worker caches only the static shell, not API responses or credentials. Offline server management is not possible. For mobile installation from another device, serve through an authenticated HTTPS reverse proxy and add appropriate network controls; the backend deliberately binds to localhost only.

**Security:** The dashboard uses a single shared token, not per-user accounts or role-based permissions. Do not expose it directly to the internet. The server configs are shell-readable by the existing manager, so treat them as trusted local files. Test on a disposable server before use. Full RBAC and audit logs are not implemented.
