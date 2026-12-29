# Easy Linux installation (beginner friendly)

This guide covers common Linux distributions. It does **not** promise compatibility with every Linux distribution or every Minecraft loader. The project requires **Bash 4+, Python 3.9+, `screen`, `tar`, `find`, `sort`, `pgrep`, `ps`, and `flock`**. Java-based Minecraft servers also require a suitable Java version. Pumpkin does not require Java.

## 1. Install prerequisites

Choose **only one** command group for your Linux distribution. Package names can vary on older releases or minimal installations. Install `git` too if you want to clone the repository.

### Ubuntu / Debian / Linux Mint / Pop!_OS
```bash
sudo apt update
sudo apt install -y git bash python3 screen default-jre curl tar findutils procps util-linux coreutils unzip
```

### Fedora
```bash
sudo dnf install -y git bash python3 screen java-21-openjdk-headless curl tar findutils procps-ng util-linux coreutils unzip
```

### Arch Linux / Manjaro / EndeavourOS
```bash
sudo pacman -Syu --needed git bash python screen jre-openjdk curl tar findutils procps-ng util-linux coreutils unzip
```

### openSUSE Tumbleweed / Leap
```bash
sudo zypper install git bash python3 screen java-21-openjdk-headless curl tar findutils procps util-linux coreutils unzip
```

### Alpine Linux (advanced)
```bash
sudo apk add git bash python3 screen openjdk21-jre-headless curl tar findutils procps util-linux coreutils unzip
```

On Alpine, check the exact package names and Java availability for your Alpine release. The project is primarily tested on GNU/Linux and some shell tools may behave differently on BusyBox. Use the Docker approach or a GNU-based distribution if you encounter incompatibilities.

### Other distributions
Install the equivalent packages using your distribution's package manager. Do not run commands from a different distribution blindly. Check versions with `bash --version`, `python3 --version`, `java -version`, and run the dependency checker below.

## 2. Download and check
```bash
git clone https://<scrubbed-url-domain>/blo67-source/mc-server-manger.git
cd mc-server-manger
bash scripts/check-deps.sh
```

If a dependency is missing, install it before proceeding. The checker never installs packages or changes system settings.

## 3. Configure a server
```bash
cp .env.example .env
```

Open `.env` with your preferred text editor. Set `MC_DIR` to a directory you own, such as `/home/YOUR_USER/minecraft/server`, and `BACKUP_DIR` to a different writable directory. Set a unique `SCREEN_NAME` for each server. Never commit `.env` or share authentication tokens.

## 4. Install and start Minecraft
```bash
bash scripts/mc-manager.sh loaders
bash scripts/mc-manager.sh install fabric
```

Read and accept Mojang's EULA yourself by setting `eula=true` in the generated `eula.txt` **only if you agree to its terms**. Then:
```bash
bash scripts/mc-manager.sh start
bash scripts/mc-manager.sh status
```

If Java fails, check the Java version required by your selected Minecraft version and loader. `default-jre` is not guaranteed to be the right version.

## 5. Open the dashboard
```bash
bash scripts/mc-manager.sh ui
```

Open `<scrubbed-url-domain> on the same machine. To access remotely, use an HTTPS reverse proxy with authentication; do not expose an unauthenticated dashboard.

## Multiple servers and mobile dashboard (optional)

Create `servers/alpha.env` and `servers/beta.env` from `.env.example` and give each unique server directory, backup directory, screen name, Minecraft port and UI port.
```bash
bash scripts/mc-fleet.sh list
bash scripts/mc-fleet.sh alpha status
```

For the experimental mobile-friendly PWA dashboard, set a long `FLEET_UI_TOKEN` environment variable and run `python3 scripts/mc-fleet-ui.py`. It listens on `127.0.0.1:8090`. See [FLEET_UI.md](FLEET_UI.md). It is not a complete user account system.

## Docker alternative (optional)

If Docker Engine and Docker Compose plugin are already installed, see [DOCKER_AND_METRICS.md](DOCKER_AND_METRICS.md). Docker is not installed by the commands above. Set `UI_TOKEN` before using Compose.

## Troubleshooting

- **`screen: command not found`**: install `screen` for your distribution, then rerun the checker.
- **`java: command not found`**: install a compatible Java runtime, or use Pumpkin.
- **Server stops immediately**: check `bash scripts/mc-manager.sh logs 100`, `eula.txt`, Java version, and available RAM.
- **Port already in use**: change the Minecraft `server-port` and/or `UI_PORT` to unused ports; each server needs its own.
- **Permission denied**: use writable server/backup directories owned by your account; avoid running the dashboard as root.
- **No dashboard access from another device**: the default localhost binding is intentional. Use a secure reverse proxy rather than exposing the UI directly.
- **Firewall**: allow only the Minecraft game port you actually need. Keep the management interface private.

## Test before production
```bash
bash -n scripts/mc-manager.sh scripts/check-deps.sh
python3 -m py_compile scripts/mc-ui.py scripts/mc-fleet-ui.py
bash tests/test_mc_manager.sh
python3 -m unittest tests/test_mc_ui.py -v
```

If a command fails, do not deploy the change to your production world. Keep independent backups.
