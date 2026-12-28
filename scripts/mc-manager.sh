#!/usr/bin/env bash
set -euo pipefail

MC_DIR="${MC_DIR:-/opt/minecraft/server}"
BACKUP_DIR="${BACKUP_DIR:-/opt/minecraft/backups}"
SERVER_JAR="${SERVER_JAR:-server.jar}"
MIN_RAM="${MIN_RAM:-2G}"
MAX_RAM="${MAX_RAM:-4G}"
SCREEN_NAME="${SCREEN_NAME:-mc-server}"
KEEP_BACKUPS="${KEEP_BACKUPS:-7}"
WEBHOOK_URL="${WEBHOOK_URL:-}"
JAR_DOWNLOAD_URL="${JAR_DOWNLOAD_URL:-}"
SYSTEMD_SERVICE_NAME="${SYSTEMD_SERVICE_NAME:-mc-server}"
RUN_AS_USER="${RUN_AS_USER:-$(whoami)}"

JVM_FLAGS=(
    "-Xms${MIN_RAM}"
    "-Xmx${MAX_RAM}"
    "-XX:+UseG1GC"
    "-XX:+ParallelRefProcEnabled"
    "-XX:MaxGCPauseMillis=200"
    "-XX:+UnlockExperimentalVMOptions"
    "-XX:+DisableExplicitGC"
    "-XX:+AlwaysPreTouch"
)

require_cmd() {
    if ! command -v "$1" >/dev/null 2>&1; then
        echo "Missing required command: $1"
        exit 1
    fi
}

is_running() {
    screen -list 2>/dev/null | grep -q "[[:space:]]${SCREEN_NAME}[[:space:]]"
}

notify() {
    local msg="$1"
    if [[ -z "${WEBHOOK_URL}" ]] || ! command -v curl >/dev/null 2>&1; then
        return 0
    fi
    curl -fsS -H "Content-Type: application/json" \
        -d "{\"content\":\"${msg}\",\"text\":\"${msg}\"}" \
        "${WEBHOOK_URL}" >/dev/null 2>&1 || true
}

start_server() {
    require_cmd java
    require_cmd screen
    if is_running; then
        echo "Server already running in screen session '${SCREEN_NAME}'."
        return 0
    fi
    if [[ ! -f "${MC_DIR}/${SERVER_JAR}" ]]; then
        echo "JAR not found: ${MC_DIR}/${SERVER_JAR}"
        exit 1
    fi
    screen -dmS "${SCREEN_NAME}" bash -c "cd '${MC_DIR}' && exec java ${JVM_FLAGS[*]} -jar '${SERVER_JAR}' nogui"
    sleep 2
    echo "Server started."
    notify "[Minecraft] '${SCREEN_NAME}' started."
}

stop_server() {
    if ! is_running; then
        echo "Server is not running."
        return 0
    fi
    screen -S "${SCREEN_NAME}" -X stuff "stop$(printf '\r')"
    for _ in {1..30}; do
        if ! is_running; then
            echo "Server stopped cleanly."
            notify "[Minecraft] '${SCREEN_NAME}' stopped."
            return 0
        fi
        sleep 1
    done
    echo "Warning: Server did not stop within 30s."
}

status_server() {
    if is_running; then
        echo "Status: RUNNING (${SCREEN_NAME})"
    else
        echo "Status: STOPPED"
    fi
}

stats_server() {
    status_server
    local pids
    pids=$(pgrep -f "[j]ava.*${SERVER_JAR}" || true)
    if [[ -z "${pids}" ]]; then
        echo "No active Java process found."
        return 0
    fi
    ps -p "${pids// /,}" -o pid,ppid,%cpu,%mem,rss,etime,cmd --sort=-%mem
}

console_attach() {
    require_cmd screen
    is_running || { echo "Server is not running."; exit 1; }
    screen -r "${SCREEN_NAME}"
}

backup_server() {
    require_cmd tar
    mkdir -p "${BACKUP_DIR}"
    local file="mc_backup_$(date +%Y%m%d_%H%M%S).tar.gz"
    tar -czf "${BACKUP_DIR}/${file}" -C "${MC_DIR}" .
    if [[ "${KEEP_BACKUPS}" -gt 0 ]]; then
        ls -1t "${BACKUP_DIR}"/mc_backup_*.tar.gz 2>/dev/null | tail -n +"$((KEEP_BACKUPS + 1))" | xargs -r rm -f
    fi
    echo "Backup created: ${BACKUP_DIR}/${file}"
    notify "[Minecraft] Backup created: ${file}"
}

update_jar() {
    require_cmd curl
    [[ -n "${JAR_DOWNLOAD_URL}" ]] || { echo "JAR_DOWNLOAD_URL is not set."; exit 1; }
    backup_server
    stop_server
    curl -fsSL "${JAR_DOWNLOAD_URL}" -o "${MC_DIR}/${SERVER_JAR}.tmp"
    mv "${MC_DIR}/${SERVER_JAR}.tmp" "${MC_DIR}/${SERVER_JAR}"
    echo "JAR updated."
    notify "[Minecraft] JAR '${SERVER_JAR}' updated."
}

install_service() {
    command -v systemctl >/dev/null 2>&1 || { echo "systemctl not available."; exit 1; }
    local unit="/etc/systemd/system/${SYSTEMD_SERVICE_NAME}.service"
    local self_path
    self_path="$(readlink -f "$0")"
    sudo tee "${unit}" >/dev/null <<EOF
[Unit]
Description=Minecraft Server Manager (${SYSTEMD_SERVICE_NAME})
After=network.target

[Service]
Type=oneshot
RemainAfterExit=yes
User=${RUN_AS_USER}
ExecStart=${self_path} start
ExecStop=${self_path} stop

[Install]
WantedBy=multi-user.target
EOF
    sudo systemctl daemon-reload
    sudo systemctl enable "${SYSTEMD_SERVICE_NAME}.service"
    echo "Enabled ${SYSTEMD_SERVICE_NAME}.service"
}

case "${1:-}" in
    start) start_server ;;
    stop) stop_server ;;
    restart) stop_server; backup_server; start_server ;;
    status) status_server ;;
    stats) stats_server ;;
    console) console_attach ;;
    backup) backup_server ;;
    update-jar) update_jar ;;
    install-service) install_service ;;
    *)
        echo "Usage: $0 {start|stop|restart|status|stats|console|backup|update-jar|install-service}"
        exit 1
        ;;
esac
