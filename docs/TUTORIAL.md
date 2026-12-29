# Fabric Minecraft Server Manager — Tutorial

This step-by-step guide walks you through setting up a **Fabric** Minecraft server on Linux from scratch using this repo, managing mods and backups, and controlling it from the **Web UI**.

---

## Prerequisites

Install the required tools on your Linux machine (Ubuntu/Debian example):

```bash
sudo apt update
sudo apt install -y git screen curl tar unzip util-linux python3 openjdk-21-jre-headless
```

> **Java version tip:** Modern Minecraft (`1.20.5+` / `1.21+`) requires **Java 21**. Older versions may need Java 17 or Java 8. Check with:
> ```bash
> java -version
> ```

---

## 1. Clone and Configure

```bash
git clone https://github.com/blo67-source/redesigned-octo-broccoli.git
cd redesigned-octo-broccoli
cp .env.example .env
```

Edit `.env` with your favorite editor (`nano .env`):

```ini
MC_DIR=/opt/minecraft/server
BACKUP_DIR=/opt/minecraft/backups
SERVER_JAR=fabric-server-launch.jar

MIN_RAM=2G
MAX_RAM=4G

MC_VERSION=latest
FABRIC_LOADER_VERSION=latest
FABRIC_INSTALLER_VERSION=latest

UI_HOST=127.0.0.1
UI_PORT=8080
UI_TOKEN=change-me-to-a-long-random-secret
```

Make sure the directories exist and are owned by your user:

```bash
sudo mkdir -p /opt/minecraft/server /opt/minecraft/backups
sudo chown -R "$USER":"$USER" /opt/minecraft
```

> Keep `BACKUP_DIR` **outside** `MC_DIR` so backups don't include old backup archives.

---

## 2. Install the Fabric Server

Install the latest stable Minecraft, Fabric Loader, and Installer:

```bash
./scripts/mc-manager.sh fabric-install
```

To pin specific versions instead:

```bash
./scripts/mc-manager.sh fabric-install 1.21.3 0.16.10 1.0.1
```

This downloads `fabric-server-launch.jar` from `meta.fabricmc.net`, verifies it is a valid archive, creates `${MC_DIR}/mods/`, and writes a starter `${MC_DIR}/eula.txt`.

---

## 3. Accept the Minecraft EULA

Before the server will boot, read and accept Mojang's EULA by changing `eula=false` to `eula=true`:

```bash
nano /opt/minecraft/server/eula.txt
```

```ini
eula=true
```

---

## 4. Start, Monitor, and Control the Server

Start the server in the background (`screen`):

```bash
./scripts/mc-manager.sh start
```

Check status and CPU/RAM usage:

```bash
./scripts/mc-manager.sh status
./scripts/mc-manager.sh stats
```

View recent logs or send a console command without attaching:

```bash
./scripts/mc-manager.sh logs 50
./scripts/mc-manager.sh cmd list
./scripts/mc-manager.sh cmd say Server restart in 5 minutes!
```

Attach directly to the live console:

```bash
./scripts/mc-manager.sh console
```

> **Important:** To leave the console **without** stopping the server, press `Ctrl+A`, release, then press `D`.

Stop or restart gracefully:

```bash
./scripts/mc-manager.sh restart
./scripts/mc-manager.sh stop
```

*(By default `restart` also takes a backup between stop and start. Set `BACKUP_ON_RESTART=false` in `.env` to skip that.)*

---

## 5. Install and Manage Fabric Mods

Most Fabric mods require **Fabric API** in your `mods/` folder — install it along with performance mods like Lithium or FerriteCore.

```bash
# Install from a local file
./scripts/mc-manager.sh mods add ~/Downloads/fabric-api.jar

# Install directly from a URL
./scripts/mc-manager.sh mods add https://example.com/some-mod.jar

# List installed mods (enabled and disabled)
./scripts/mc-manager.sh mods list

# Temporarily disable a mod (renames to .jar.disabled)
./scripts/mc-manager.sh mods disable some-mod.jar

# Re-enable a disabled mod
./scripts/mc-manager.sh mods enable some-mod.jar.disabled

# Permanently remove a mod
./scripts/mc-manager.sh mods remove some-mod.jar
```

Restart the server after adding, enabling, disabling, or removing mods so Fabric loads the changes:

```bash
./scripts/mc-manager.sh restart
```

---

## 6. Use the Web UI

Launch the built-in browser dashboard:

```bash
./scripts/mc-manager.sh ui
```

Open **`http://127.0.0.1:8080`** in your browser. If you set `UI_TOKEN` in `.env`, enter it when prompted.

### Accessing the Web UI on a Remote VPS (Recommended)

Keep `UI_HOST=127.0.0.1` on the server and forward the port over SSH from your own computer:

```bash
ssh -L 8080:127.0.0.1:8080 user@your-server-ip
```

Then open `http://127.0.0.1:8080` locally — traffic stays encrypted over SSH and the UI is never exposed to the public internet.

### What You Can Do in the UI

- **Console & Stats:** Start/Stop/Restart/Backup buttons, live CPU/RAM/RSS/uptime tiles, filterable auto-refreshing logs, and a command bar (use `↑` / `↓` for command history).
- **Mods:** Drag-and-drop `.jar` uploads, add mods from a URL, enable/disable toggle, and remove.
- **Backups:** Create backups on demand, view sizes/timestamps, and restore (server must be stopped first).
- **Fabric Setup:** Choose Minecraft, Loader, and Installer versions from `meta.fabricmc.net` and install or update in one click.

---

## 7. Backups and Restores

Create a manual backup (safe while the server is running — automatically runs `save-off` / `save-all flush` / `save-on`):

```bash
./scripts/mc-manager.sh backup
```

List available backups:

```bash
./scripts/mc-manager.sh backups
```

Restore a backup:

```bash
./scripts/mc-manager.sh stop
./scripts/mc-manager.sh restore mc_backup_YYYYMMDD_HHMMSS.tar.gz
./scripts/mc-manager.sh start
```

### Automate Daily Backups with Cron

```bash
crontab -e
```

Add (replace `/path/to/...` with your actual clone path):

```cron
0 4 * * * /path/to/redesigned-octo-broccoli/scripts/mc-manager.sh backup >> /var/log/mc-backup.log 2>&1
```

Old archives beyond `KEEP_BACKUPS` (default `7`) are pruned automatically.

---

## 8. Run on Boot with `systemd`

```bash
sudo ./scripts/mc-manager.sh install-service
sudo systemctl start mc-server
sudo systemctl status mc-server
```

Your `.env` file is automatically linked via `EnvironmentFile`, so the service uses the same paths, RAM limits, and Fabric settings.

---

## 9. Updating Fabric

Update to the latest stable Fabric JAR configured by `MC_VERSION` / `FABRIC_LOADER_VERSION` / `FABRIC_INSTALLER_VERSION`:

```bash
./scripts/mc-manager.sh update-jar
```

This downloads and verifies the new JAR first, stops the server if running, creates a backup, saves the old JAR as `fabric-server-launch.jar.bak`, replaces the JAR, and restarts the server automatically.

> Remember to update your mods in `mods/` whenever you upgrade Minecraft to a new minor version.

---

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `Server failed to stay running` | Check `./scripts/mc-manager.sh logs 100`. Common causes: `eula=false`, wrong Java version, incompatible mod, or port `25565` already in use. |
| `Missing required command: screen` | Install with `sudo apt install screen`. |
| `Permission denied` on `./scripts/mc-manager.sh` | Run `chmod +x scripts/mc-manager.sh scripts/mc-ui.py`. |
| `UI` asks for `UI_TOKEN` | Enter the value of `UI_TOKEN` from your `.env` file. |
| Can't connect to server from friends' PCs | Allow TCP port `25565` in your firewall (`sudo ufw allow 25565/tcp`) and forward port `25565` on your router if self-hosting at home. |
| Mod causes crash after installing | Disable it with `./scripts/mc-manager.sh mods disable <mod.jar>` and restart. |
| Roll back a bad JAR update | Stop the server, replace `fabric-server-launch.jar` with `fabric-server-launch.jar.bak`, and start again. |
