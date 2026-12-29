# Fabric Minecraft Server Manager

A lightweight Bash + zero-dependency Web UI manager for self-hosted **Fabric** Minecraft servers on Linux.

> **New here?** Follow the step-by-step **[Tutorial](docs/TUTORIAL.md)** to set up Fabric, mods, backups, `systemd`, and the Web UI from scratch.

## Features

- **Multi-loader & Pumpkin setup**: Install or update **Fabric**, **Quilt**, **Paper**, **Folia**, **Purpur**, **Vanilla**, **Forge**, **NeoForge**, or **Pumpkin** (native Rust binary, no Java required) from CLI (`loaders`, `install <type>`, `fabric-install`, `update-jar`) or the Web UI
- **Mod management**: List, upload/add, enable, disable, and remove `.jar` mods in `${MC_DIR}/mods` from CLI or Web UI
- **Zero-dependency Web UI** (`scripts/mc-ui.py`): Dark, responsive browser dashboard powered by Python 3's standard library — live status & resource stats, console log viewer with filtering & command history, mod drag-and-drop uploads, backups & restore, and multi-loader Server Setup
- **Safe operations**: Exact `screen` session matching, timeout-aware graceful shutdown, live-safe backups (`save-off` / `save-all flush` / `save-on`), collision-safe archive writes, backup/restore locking, retention pruning, JSON-escaped webhooks, optional `UI_TOKEN` auth, and `systemd` unit generation

## Requirements

- Linux with Bash 4+ and Python 3.9+
- `java` (not required for **Pumpkin**) and `screen`
- `tar`, `find`, `sort`, `pgrep`, `ps`, `flock` (util-linux, for backup/restore)
- Optional: `curl` (downloads, webhooks, mod URLs), `sha256sum` & `unzip` (archive verification), `systemctl` (`install-service`)

## Quick Start

```bash
git clone https://github.com/blo67-source/mc-server-manger.git
cd mc-server-manger
cp .env.example .env
# Edit .env with your MC_DIR, BACKUP_DIR, RAM limits, etc.

# List supported loaders (fabric, quilt, vanilla, paper, folia, purpur, forge, neoforge, pumpkin)
./scripts/mc-manager.sh loaders

# Install a server (examples):
./scripts/mc-manager.sh install fabric
./scripts/mc-manager.sh install paper latest
./scripts/mc-manager.sh install pumpkin latest   # Native Rust, no Java or EULA needed

# Accept Mojang's EULA in ${MC_DIR}/eula.txt (eula=true) for Java servers, then start:
./scripts/mc-manager.sh start

# Open the web dashboard (default: http://127.0.0.1:8080)
./scripts/mc-manager.sh ui
```

## CLI Usage

| Command | Description |
| --- | --- |
| `./scripts/mc-manager.sh start` | Start the configured server in a detached `screen` session and verify it stays up |
| `./scripts/mc-manager.sh stop` | Send `stop` and wait up to `STOP_TIMEOUT` seconds (exits `1` on timeout) |
| `./scripts/mc-manager.sh restart` | Stop, back up (if `BACKUP_ON_RESTART=true`), and start |
| `./scripts/mc-manager.sh status` | Show `RUNNING (<pid>.<name>)` or `STOPPED` |
| `./scripts/mc-manager.sh stats` | Show status and CPU/memory stats for the active server process |
| `./scripts/mc-manager.sh console` | Attach to the live `screen` console (detach with `Ctrl+A`, then `D`) |
| `./scripts/mc-manager.sh cmd <command...>` | Send a command to the running server console |
| `./scripts/mc-manager.sh logs [lines]` | Show the last `N` lines of `${MC_DIR}/logs/latest.log` (default: `100`) |
| `./scripts/mc-manager.sh backup` | Create a timestamped `.tar.gz` backup and prune to `KEEP_BACKUPS` |
| `./scripts/mc-manager.sh backups` | List existing backup archives (newest first) |
| `./scripts/mc-manager.sh restore <file.tar.gz>` | Restore a backup archive (server must be stopped) |
| `./scripts/mc-manager.sh loaders [installed]` | List supported loaders or installed loaders on disk |
| `./scripts/mc-manager.sh install <type> [mc] [loader] [installer]` | Install Fabric, Quilt, Vanilla, Paper, Folia, Purpur, Forge, NeoForge, or Pumpkin |
| `./scripts/mc-manager.sh switch <type>` | Switch active loader anytime without deleting other installed ones |
| `./scripts/mc-manager.sh fabric-install [mc] [loader] [installer]` | Alias for `install fabric [mc] [loader] [installer]` |
| `./scripts/mc-manager.sh update-jar` | Update the active loader (or `JAR_DOWNLOAD_URL` if set), keeping `.bak` |
| `./scripts/mc-manager.sh world <list\|use <name>\|create <name> [seed]>` | List, switch, or create worlds (`level-name` / `level-seed`) |
| `./scripts/mc-manager.sh mods list` | List enabled/disabled mods in `${MC_DIR}/mods` |
| `./scripts/mc-manager.sh mods add <path\|url>` | Install a validated `.jar` mod from a local file or URL |
| `./scripts/mc-manager.sh mods enable <name>` | Enable a `.jar.disabled` mod |
| `./scripts/mc-manager.sh mods disable <name>` | Disable a `.jar` mod |
| `./scripts/mc-manager.sh mods remove <name>` | Remove a `.jar` or `.jar.disabled` mod |
| `./scripts/mc-manager.sh ui` | Launch the local Web UI on `UI_HOST:UI_PORT` |
| `./scripts/mc-manager.sh install-service` | Install and enable a `systemd` unit using your config file if present |
| `./scripts/mc-manager.sh help` | Show usage and configuration summary |

## Web UI

Start the dashboard with:

```bash
./scripts/mc-manager.sh ui
```

By default, it binds to `127.0.0.1:8080`. If you expose it beyond localhost (preferably behind an HTTPS reverse proxy), set `UI_TOKEN` in `.env` — all `/api/*` endpoints enforce constant-time `X-UI-Token` verification.

Dashboard sections:
- **Console & Stats**: Start/Stop/Restart/Backup buttons, active Loader & World cards, CPU/RAM/RSS/uptime tiles, server and backup filesystem free-space meters (low-space warning at 90% used), log viewer with filter & auto-refresh, and command bar with arrow-key history.
- **Worlds**: View available worlds, switch active `level-name`, or create a new world with an optional seed.
- **Mods**: Drag-and-drop `.jar` upload, install-from-URL, enable/disable toggle, and removal.
- **Backups**: Create backups, view archive sizes/timestamps, and restore when stopped.
- **Server Setup**: Switch between already-installed loaders anytime without deleting old ones, or install/update Fabric, Quilt, Paper, Folia, Purpur, Vanilla, Forge, NeoForge, or Pumpkin.
- **Settings & RAM**: Edit `MIN_RAM`, `MAX_RAM`, JVM flags, backup/timeout options, webhooks, and `server.properties` directly from the browser.
- **Manager CLI**: Run `mc-manager.sh` commands directly from the Web UI with quick-action buttons and command history.

## Configuration

Settings can be placed in `.env` (auto-loaded from the repo root), passed via `CONFIG_FILE=/path/to/file`, or set directly in the environment (shell environment variables take precedence). See [.env.example](.env.example).

| Variable | Default | Description |
| --- | --- | --- |
| `MC_DIR` | `/opt/minecraft/server` | Path to the Minecraft server directory |
| `BACKUP_DIR` | `/opt/minecraft/backups` | Directory where backups are stored |
| `SERVER_JAR` | `fabric-server-launch.jar` | JAR filename inside `MC_DIR` |
| `MC_VERSION` | `latest` | Minecraft version for Fabric install/update |
| `FABRIC_LOADER_VERSION` | `latest` | Fabric Loader version (`latest` = latest stable) |
| `FABRIC_INSTALLER_VERSION` | `latest` | Fabric Installer version (`latest` = latest stable) |
| `FABRIC_META_URL` | `https://meta.fabricmc.net` | Fabric Meta API base URL |
| `MIN_RAM` / `MAX_RAM` | `2G` / `4G` | JVM initial / maximum heap (`-Xms` / `-Xmx`) |
| `EXTRA_JVM_FLAGS` | *(empty)* | Optional space-separated JVM flags |
| `SCREEN_NAME` | `mc-server` | `screen` session name |
| `START_WAIT` / `STOP_TIMEOUT` | `2` / `30` | Startup verify delay and graceful shutdown timeout (seconds) |
| `KEEP_BACKUPS` | `7` | Number of newest backups to retain (`0` disables pruning) |
| `BACKUP_ON_RESTART` | `true` | Run `backup` between `stop` and `start` on `restart` |
| `WEBHOOK_URL` | *(empty)* | Optional incoming webhook URL for status notifications |
| `JAR_DOWNLOAD_URL` | *(empty)* | Optional override URL for `update-jar` |
| `JAR_SHA256` | *(empty)* | Optional expected SHA-256 hex digest for downloads |
| `UI_HOST` / `UI_PORT` | `127.0.0.1` / `8080` | Bind host and port for `mc-manager.sh ui` |
| `UI_TOKEN` | *(empty)* | Optional token required by `/api/*` endpoints |
| `SYSTEMD_SERVICE_NAME` | `mc-server` | Unit name installed by `install-service` |
| `RUN_AS_USER` | current user | User configured in the `systemd` unit |

## Automation

### systemd

```bash
sudo ./scripts/mc-manager.sh install-service
sudo systemctl start mc-server
sudo systemctl status mc-server
```

### Backup reliability

Backup and restore commands are mutually exclusive for a configured backup directory.
Backups use unique filenames and are published only after archive creation and an
attempt to resume automatic world saving. If pausing or flushing fails, the
operation aborts and attempts to send `save-on` before exiting. Live backups
remain best-effort: screen sends console commands without confirming completion
inside Minecraft. Stop the server for the strongest consistency guarantee.
Restore overlays files from the archive; it does not remove newer files that
are absent from the archive. Keep an independent backup of important worlds.

### Scheduled Backups (cron)

```cron
0 4 * * * /path/to/mc-server-manger/scripts/mc-manager.sh backup >> /var/log/mc-backup.log 2>&1
```

## Development

```bash
bash -n scripts/mc-manager.sh tests/test_mc_manager.sh
python3 -m py_compile scripts/mc-ui.py
shellcheck -S warning scripts/mc-manager.sh tests/test_mc_manager.sh
bash tests/test_mc_manager.sh
python3 -m unittest tests/test_mc_ui.py -v
```

## License

[MIT](LICENSE)
