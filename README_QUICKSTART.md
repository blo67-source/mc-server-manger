# Minecraft Server Manager: quick start

**New to Linux?** Follow [Easy Linux installation](docs/INSTALL_LINUX.md) for Ubuntu, Debian, Mint, Fedora, Arch, Manjaro, openSUSE and Alpine guidance.

1. Install prerequisites for your distro using the guide.
2. Clone: `git clone https://<scrubbed-url-domain>/blo67-source/mc-server-manger.git%60
3. Enter folder: `cd mc-server-manger`
4. Check dependencies: `bash scripts/check-deps.sh`
5. Configure: `cp .env.example .env` and edit paths.
6. Install: `bash scripts/mc-manager.sh install fabric`
7. Accept the Minecraft EULA yourself if you agree.
8. Start: `bash scripts/mc-manager.sh start`
9. Open dashboard: `bash scripts/mc-manager.sh ui` then visit `<scrubbed-url-domain> locally.

Need multiple servers? See [ROADMAP.md](docs/ROADMAP.md) and [FLEET_UI.md](docs/FLEET_UI.md).

**Important:** This project is experimental; not every loader, distro or Java version is verified. Back up your world and never expose the dashboard without authentication and HTTPS.
