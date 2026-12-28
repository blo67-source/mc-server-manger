# Minecraft Server Manager

A lightweight Bash management script for self-hosted Minecraft servers on Linux.

## Features

- Detached `screen` session management with exact session matching (safe with dots, prefixes, and dead sockets)
- Graceful shutdown with configurable timeout (returns non-zero if the server fails to stop)
- Live-safe backups (`save-off` / `save-all flush` / `save-on` when running), atomic archive writes, and retention pruning
- Process resource stats (`stats`), live log tailing (`logs`), and one-shot console commands (`cmd`)
- Safe JSON-escaped webhook notifications (Discord / Slack-compatible)
- Verified JAR updates (`update-jar`) with temp-file cleanup, optional SHA-256 check, `.bak` rollback copy, and automatic restart if previously running
- `systemd` unit installation (`install-service`) that preserves your config via `EnvironmentFile`
- Safe `.env` / `CONFIG_FILE` loader that never executes arbitrary shell code or overrides explicit environment variables

## Requirements

- Linux with Bash 4+
- `java` and `screen`
- `tar`, `find`, `sort`, `pgrep`, `ps`
- Optional: `curl` (webhooks & `update-jar`), `sha256sum` & `unzip` (`update-jar` verification), `systemctl` (`install-service`)

## Quick Start

```bash
git clone https://github.com/blo67-source/redesigned-octo-broccoli.git
cd redesigned-octo-broccoli
cp .env.example .env
# Edit .env with your MC_DIR, BACKUP_DIR, RAM limits, etc.
./scripts/mc-manager.sh start
```

> Make sure you have accepted Mojang's EULA in `${MC_DIR}/eula.txt` (`eula=true`).

## Usage

| Command | Description |
| --- | --- |
| `./scripts/mc-manager.sh start` | Start the server in a detached `screen` session and verify it stays up |
| `./scripts/mc-manager.sh stop` | Send `stop` and wait up to `STOP_TIMEOUT` seconds (exits `1` on timeout) |
| `./scripts/mc-manager.sh restart` | Stop, back up (if `BACKUP_ON_RESTART=true`), and start |
| `./scripts/mc-manager.sh status` | Show `RUNNING (<pid>.<name>)` or `STOPPED` |
| `./scripts/mc-manager.sh stats` | Show status and CPU/memory stats for matching Java processes |
| `./scripts/mc-manager.sh console` | Attach to the live `screen` console (detach with `Ctrl+A`, then `D`) |
| `./scripts/mc-manager.sh cmd <command...>` | Send a command to the running server console |
| `./scripts/mc-manager.sh logs [lines]` | Show the last `N` lines of `${MC_DIR}/logs/latest.log` (default: `100`) |
| `./scripts/mc-manager.sh backup` | Create a timestamped `.tar.gz` backup and prune to `KEEP_BACKUPS` |
| `./scripts/mc-manager.sh update-jar` | Download, verify, stop, back up, replace the JAR (saving `.bak`), and restart if it was running |
| `./scripts/mc-manager.sh install-service` | Install and enable a `systemd` unit using your config file if present |
| `./scripts/mc-manager.sh help` | Show usage and configuration summary |

## Configuration

Settings can be placed in `.env` (auto-loaded from the repo root), passed via `CONFIG_FILE=/path/to/file`, or set directly in the environment (shell environment variables take precedence). See [.env.example](.env.example).

| Variable | Default | Description |
| --- | --- | --- |
| `MC_DIR` | `/opt/minecraft/server` | Path to the Minecraft server directory |
| `BACKUP_DIR` | `/opt/minecraft/backups` | Directory where backups are stored |
| `SERVER_JAR` | `server.jar` | JAR filename inside `MC_DIR` |
| `MIN_RAM` | `2G` | JVM initial heap (`-Xms`) |
| `MAX_RAM` | `4G` | JVM maximum heap (`-Xmx`) |
| `EXTRA_JVM_FLAGS` | *(empty)* | Optional space-separated JVM flags |
| `SCREEN_NAME` | `mc-server` | `screen` session name |
| `START_WAIT` | `2` | Seconds to wait after launch before verifying the session is running |
| `STOP_TIMEOUT` | `30` | Seconds to wait for graceful shutdown |
| `KEEP_BACKUPS` | `7` | Number of newest backups to retain (`0` disables pruning) |
| `BACKUP_ON_RESTART` | `true` | Run `backup` between `stop` and `start` on `restart` |
| `WEBHOOK_URL` | *(empty)* | Optional incoming webhook URL for status notifications |
| `JAR_DOWNLOAD_URL` | *(empty)* | `http://` or `https://` URL for `update-jar` |
| `JAR_SHA256` | *(empty)* | Optional expected SHA-256 hex digest for `update-jar` |
| `SYSTEMD_SERVICE_NAME` | `mc-server` | Unit name installed by `install-service` |
| `RUN_AS_USER` | current user | User configured in the `systemd` unit |

## Restoring a Backup

```bash
./scripts/mc-manager.sh stop
tar -xzf /opt/minecraft/backups/mc_backup_YYYYMMDD_HHMMSS.tar.gz -C /opt/minecraft/server
./scripts/mc-manager.sh start
```

> Keep `BACKUP_DIR` outside `MC_DIR` so backups don't recursively include previous archives.

## Automation

### systemd

```bash
sudo ./scripts/mc-manager.sh install-service
sudo systemctl start mc-server
sudo systemctl status mc-server
```

If `.env` (or `CONFIG_FILE`) exists when running `install-service`, the generated unit references it via `EnvironmentFile=-...`.

### Scheduled Backups (cron)

Run a daily backup at 04:00:

```cron
0 4 * * * /path/to/redesigned-octo-broccoli/scripts/mc-manager.sh backup >> /var/log/mc-backup.log 2>&1
```

## Development

```bash
bash -n scripts/mc-manager.sh tests/test_mc_manager.sh
shellcheck -S warning scripts/mc-manager.sh tests/test_mc_manager.sh
bash tests/test_mc_manager.sh
```

## License

[MIT](LICENSE)
