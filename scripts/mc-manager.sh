#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
DEFAULT_CONFIG_FILE="${REPO_ROOT}/.env"

# Load simple KEY=VALUE pairs for known settings without overriding explicit env vars
# and without executing arbitrary code from the config file.
load_config() {
    local cfg="${CONFIG_FILE:-}"
    if [[ -n "${cfg}" ]]; then
        if [[ ! -f "${cfg}" ]]; then
            echo "Error: CONFIG_FILE not found: ${cfg}" >&2
            exit 1
        fi
    elif [[ -f "${DEFAULT_CONFIG_FILE}" ]]; then
        cfg="${DEFAULT_CONFIG_FILE}"
    fi
    [[ -n "${cfg}" ]] || return 0

    local line key val
    while IFS= read -r line || [[ -n "${line}" ]]; do
        # Strip optional CR and surrounding whitespace
        line="${line%$'\r'}"
        [[ "${line}" =~ ^[[:space:]]*(#|$) ]] && continue
        [[ "${line}" == *=* ]] || continue

        key="${line%%=*}"
        val="${line#*=}"
        # Trim whitespace around key
        key="${key#"${key%%[![:space:]]*}"}"
        key="${key%"${key##*[![:space:]]}"}"

        case "${key}" in
            MC_DIR|BACKUP_DIR|SERVER_JAR|MIN_RAM|MAX_RAM|EXTRA_JVM_FLAGS|\
            SCREEN_NAME|KEEP_BACKUPS|STOP_TIMEOUT|START_WAIT|BACKUP_ON_RESTART|\
            WEBHOOK_URL|JAR_DOWNLOAD_URL|JAR_SHA256|SYSTEMD_SERVICE_NAME|RUN_AS_USER)
                ;;
            *)
                continue
                ;;
        esac

        # Preserve environment variables already set by the caller
        if [[ -n "${!key+x}" ]]; then
            continue
        fi

        # Strip matching single or double quotes around value
        if [[ "${#val}" -ge 2 ]]; then
            if [[ "${val}" == \"*\" && "${val}" == *\" ]]; then
                val="${val:1:${#val}-2}"
            elif [[ "${val}" == \'*\' && "${val}" == *\' ]]; then
                val="${val:1:${#val}-2}"
            fi
        fi

        printf -v "${key}" '%s' "${val}"
    done < "${cfg}"
}

load_config

MC_DIR="${MC_DIR:-/opt/minecraft/server}"
BACKUP_DIR="${BACKUP_DIR:-/opt/minecraft/backups}"
SERVER_JAR="${SERVER_JAR:-server.jar}"
MIN_RAM="${MIN_RAM:-2G}"
MAX_RAM="${MAX_RAM:-4G}"
EXTRA_JVM_FLAGS="${EXTRA_JVM_FLAGS:-}"
SCREEN_NAME="${SCREEN_NAME:-mc-server}"
KEEP_BACKUPS="${KEEP_BACKUPS:-7}"
STOP_TIMEOUT="${STOP_TIMEOUT:-30}"
START_WAIT="${START_WAIT:-2}"
BACKUP_ON_RESTART="${BACKUP_ON_RESTART:-true}"
WEBHOOK_URL="${WEBHOOK_URL:-}"
JAR_DOWNLOAD_URL="${JAR_DOWNLOAD_URL:-}"
JAR_SHA256="${JAR_SHA256:-}"
SYSTEMD_SERVICE_NAME="${SYSTEMD_SERVICE_NAME:-mc-server}"
RUN_AS_USER="${RUN_AS_USER:-$(id -un)}"

JVM_FLAGS=(
    "-Xms${MIN_RAM}"
    "-Xmx${MAX_RAM}"
    "-XX:+UseG1GC"
    "-XX:+ParallelRefProcEnabled"
    "-XX:MaxGCPauseMillis=200"
    "-XX:+DisableExplicitGC"
    "-XX:+AlwaysPreTouch"
)
if [[ -n "${EXTRA_JVM_FLAGS}" ]]; then
    read -r -a _extra_flags <<< "${EXTRA_JVM_FLAGS}"
    JVM_FLAGS+=("${_extra_flags[@]}")
fi

die() {
    echo "Error: $*" >&2
    exit 1
}

require_cmd() {
    if ! command -v "$1" >/dev/null 2>&1; then
        die "Missing required command: $1"
    fi
}

require_uint() {
    local name="$1"
    local val="$2"
    if [[ ! "${val}" =~ ^[0-9]+$ ]]; then
        die "${name} must be a non-negative integer (got '${val}')."
    fi
}

escape_ere() {
    printf '%s' "$1" | sed 's/[][\.^$*+?(){}|]/\\&/g'
}

json_escape() {
    local s="$1"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    s="${s//$'\n'/\\n}"
    s="${s//$'\r'/\\r}"
    s="${s//$'\t'/\\t}"
    printf '%s' "${s}"
}

# Print the exact "<pid>.<SCREEN_NAME>" socket ID of a live screen session, or return 1.
get_screen_id() {
    local out
    out="$(screen -list 2>/dev/null || true)"
    # Pass via ENVIRON so backslashes in SCREEN_NAME are not interpreted by awk -v.
    SCREEN_NAME="${SCREEN_NAME}" awk '
        /\(Dead/ { next }
        {
            name = ENVIRON["SCREEN_NAME"]
            sub(/^[ \t]+/, "")
            split($1, parts, ".")
            if (length(parts) >= 2 && parts[1] ~ /^[0-9]+$/) {
                prefix = parts[1] "."
                # Match up to trailing "(timestamp) (Detached)" status columns
                line = $0
                sub(/[ \t]+\([^)]*\)([ \t]+\([^)]*\))*[ \t]*$/, "", line)
                if (substr(line, length(prefix) + 1) == name) {
                    print line
                    found = 1
                    exit 0
                }
            }
        }
        END { exit(found ? 0 : 1) }
    ' <<< "${out}"
}

is_running() {
    get_screen_id >/dev/null 2>&1
}

send_screen_cmd() {
    local cmd="$1"
    local session_id
    if ! session_id="$(get_screen_id)"; then
        echo "Error: server is not running." >&2
        return 1
    fi
    screen -S "${session_id}" -p 0 -X stuff "${cmd}"$'\r'
}

notify() {
    local msg="$1"
    if [[ -z "${WEBHOOK_URL}" ]] || ! command -v curl >/dev/null 2>&1; then
        return 0
    fi
    local escaped payload
    escaped="$(json_escape "${msg}")"
    payload="{\"content\":\"${escaped}\",\"text\":\"${escaped}\"}"
    if ! curl --connect-timeout 5 --max-time 10 -fsS \
        -H "Content-Type: application/json" \
        -d "${payload}" \
        "${WEBHOOK_URL}" >/dev/null 2>&1; then
        echo "Warning: failed to send webhook notification." >&2
    fi
}

start_server() {
    require_cmd java
    require_cmd screen
    require_uint "START_WAIT" "${START_WAIT}"

    if is_running; then
        echo "Server already running in screen session '${SCREEN_NAME}'."
        return 0
    fi
    [[ -d "${MC_DIR}" ]] || die "Server directory not found: ${MC_DIR}"
    [[ -f "${MC_DIR}/${SERVER_JAR}" ]] || die "JAR not found: ${MC_DIR}/${SERVER_JAR}"

    if [[ -f "${MC_DIR}/eula.txt" ]] \
        && grep -qiE '^[[:space:]]*eula[[:space:]]*=[[:space:]]*false' "${MC_DIR}/eula.txt" \
        && ! grep -qiE '^[[:space:]]*eula[[:space:]]*=[[:space:]]*true' "${MC_DIR}/eula.txt"; then
        echo "Warning: ${MC_DIR}/eula.txt has eula=false; the server may exit immediately." >&2
    fi

    screen -dmS "${SCREEN_NAME}" bash -c 'cd -- "$1" && shift && exec java "$@"' _ \
        "${MC_DIR}" "${JVM_FLAGS[@]}" -jar "${SERVER_JAR}" nogui

    if [[ "${START_WAIT}" -gt 0 ]]; then
        sleep "${START_WAIT}"
    fi
    if ! is_running; then
        echo "Error: server failed to stay running. Check ${MC_DIR}/logs/latest.log" >&2
        notify "[Minecraft] '${SCREEN_NAME}' failed to start."
        return 1
    fi

    echo "Server started (${SCREEN_NAME})."
    notify "[Minecraft] '${SCREEN_NAME}' started."
}

stop_server() {
    require_cmd screen
    require_uint "STOP_TIMEOUT" "${STOP_TIMEOUT}"

    local session_id
    if ! session_id="$(get_screen_id)"; then
        echo "Server is not running."
        return 0
    fi

    screen -S "${session_id}" -p 0 -X stuff $'stop\r'
    local i
    for ((i = 1; i <= STOP_TIMEOUT; i++)); do
        if ! is_running; then
            echo "Server stopped cleanly."
            notify "[Minecraft] '${SCREEN_NAME}' stopped."
            return 0
        fi
        sleep 1
    done

    echo "Error: server did not stop within ${STOP_TIMEOUT}s." >&2
    notify "[Minecraft] Warning: '${SCREEN_NAME}' did not stop within ${STOP_TIMEOUT}s."
    return 1
}

status_server() {
    require_cmd screen
    local session_id
    if session_id="$(get_screen_id)"; then
        echo "Status: RUNNING (${session_id})"
    else
        echo "Status: STOPPED"
    fi
}

stats_server() {
    status_server
    require_cmd pgrep
    require_cmd ps

    local jar_re pids
    jar_re="$(escape_ere "${SERVER_JAR}")"
    pids="$(pgrep -d, -f "[j]ava.*${jar_re}" || true)"
    if [[ -z "${pids}" ]]; then
        echo "No active Java process found."
        return 0
    fi
    ps -p "${pids}" -o pid,ppid,%cpu,%mem,rss,etime,cmd --sort=-%mem
}

console_attach() {
    require_cmd screen
    local session_id
    session_id="$(get_screen_id)" || die "Server is not running."
    screen -r "${session_id}"
}

send_cmd() {
    require_cmd screen
    [[ "$#" -gt 0 ]] || die "Usage: $0 cmd <server command...>"
    local cmd="$*"
    send_screen_cmd "${cmd}" || exit 1
    echo "Sent command to '${SCREEN_NAME}': ${cmd}"
}

show_logs() {
    local lines="${1:-100}"
    require_uint "lines" "${lines}"
    local log_file="${MC_DIR}/logs/latest.log"
    [[ -f "${log_file}" ]] || die "Log file not found: ${log_file}"
    tail -n "${lines}" "${log_file}"
}

prune_backups() {
    require_uint "KEEP_BACKUPS" "${KEEP_BACKUPS}"
    [[ "${KEEP_BACKUPS}" -gt 0 ]] || return 0

    local -a backups=()
    local entry path
    while IFS= read -r -d '' entry; do
        path="${entry#* }"
        backups+=("${path}")
    done < <(find "${BACKUP_DIR}" -maxdepth 1 -type f -name 'mc_backup_*.tar.gz' -printf '%T@ %p\0' | sort -z -rn)

    local idx
    for ((idx = KEEP_BACKUPS; idx < ${#backups[@]}; idx++)); do
        rm -f -- "${backups[idx]}"
    done
}

backup_server() {
    require_cmd tar
    require_cmd find
    require_cmd sort
    require_uint "KEEP_BACKUPS" "${KEEP_BACKUPS}"
    [[ -d "${MC_DIR}" ]] || die "Server directory not found: ${MC_DIR}"

    mkdir -p -- "${BACKUP_DIR}"
    local file tmp_file tar_status=0 save_paused=0
    file="mc_backup_$(date +%Y%m%d_%H%M%S).tar.gz"
    tmp_file="${BACKUP_DIR}/.${file}.tmp"

    if command -v screen >/dev/null 2>&1 && is_running; then
        if send_screen_cmd "save-off" && send_screen_cmd "save-all flush"; then
            save_paused=1
            sleep 2
        fi
    fi

    if tar -czf "${tmp_file}" -C "${MC_DIR}" .; then
        tar_status=0
    else
        tar_status=$?
    fi

    if [[ "${save_paused}" -eq 1 ]]; then
        send_screen_cmd "save-on" || true
    fi

    # GNU tar exits 1 when files change during a live read; 2+ is a fatal error.
    if [[ "${tar_status}" -eq 1 && "${save_paused}" -eq 1 ]]; then
        echo "Warning: some files changed while backing up the running server." >&2
    elif [[ "${tar_status}" -ne 0 ]]; then
        rm -f -- "${tmp_file}"
        die "Backup failed (tar exit code ${tar_status})."
    fi

    mv -f -- "${tmp_file}" "${BACKUP_DIR}/${file}"
    prune_backups

    echo "Backup created: ${BACKUP_DIR}/${file}"
    notify "[Minecraft] Backup created: ${file}"
}

TMP_JAR=""
cleanup_tmp_jar() {
    if [[ -n "${TMP_JAR}" && -f "${TMP_JAR}" ]]; then
        rm -f -- "${TMP_JAR}"
    fi
}

update_jar() {
    require_cmd curl
    [[ -n "${JAR_DOWNLOAD_URL}" ]] || die "JAR_DOWNLOAD_URL is not set."
    [[ "${JAR_DOWNLOAD_URL}" =~ ^https?:// ]] || die "JAR_DOWNLOAD_URL must start with http:// or https://."
    [[ -d "${MC_DIR}" ]] || die "Server directory not found: ${MC_DIR}"

    TMP_JAR="$(mktemp "${MC_DIR}/.update-${SERVER_JAR}.XXXXXX")"
    trap cleanup_tmp_jar EXIT

    echo "Downloading ${JAR_DOWNLOAD_URL}..."
    curl -fsSL --connect-timeout 10 "${JAR_DOWNLOAD_URL}" -o "${TMP_JAR}"
    [[ -s "${TMP_JAR}" ]] || die "Downloaded JAR is empty."

    if [[ -n "${JAR_SHA256}" ]]; then
        require_cmd sha256sum
        local actual_sha
        actual_sha="$(sha256sum "${TMP_JAR}" | awk '{print $1}')"
        if [[ "${actual_sha,,}" != "${JAR_SHA256,,}" ]]; then
            die "SHA-256 mismatch (expected ${JAR_SHA256}, got ${actual_sha})."
        fi
    fi

    if command -v unzip >/dev/null 2>&1; then
        unzip -tq "${TMP_JAR}" >/dev/null || die "Downloaded file is not a valid JAR/ZIP archive."
    fi

    local was_running=0
    if command -v screen >/dev/null 2>&1 && is_running; then
        was_running=1
        stop_server || die "Aborting update because the server failed to stop cleanly."
    fi

    backup_server

    if [[ -f "${MC_DIR}/${SERVER_JAR}" ]]; then
        cp -p -- "${MC_DIR}/${SERVER_JAR}" "${MC_DIR}/${SERVER_JAR}.bak"
    fi
    mv -f -- "${TMP_JAR}" "${MC_DIR}/${SERVER_JAR}"
    TMP_JAR=""
    trap - EXIT

    echo "JAR updated: ${MC_DIR}/${SERVER_JAR}"
    notify "[Minecraft] JAR '${SERVER_JAR}' updated."

    if [[ "${was_running}" -eq 1 ]]; then
        start_server
    fi
}

run_priv() {
    if [[ "${EUID}" -eq 0 ]]; then
        "$@"
    else
        require_cmd sudo
        sudo "$@"
    fi
}

install_service() {
    require_cmd systemctl
    require_uint "STOP_TIMEOUT" "${STOP_TIMEOUT}"

    if [[ ! "${SYSTEMD_SERVICE_NAME}" =~ ^[A-Za-z0-9_.@-]+$ ]]; then
        die "Invalid SYSTEMD_SERVICE_NAME: '${SYSTEMD_SERVICE_NAME}'."
    fi
    if ! id "${RUN_AS_USER}" >/dev/null 2>&1; then
        die "User does not exist: '${RUN_AS_USER}'."
    fi

    local unit="/etc/systemd/system/${SYSTEMD_SERVICE_NAME}.service"
    local self_path env_line="" cfg=""
    self_path="$(readlink -f -- "$0")"

    if [[ -n "${CONFIG_FILE:-}" && -f "${CONFIG_FILE}" ]]; then
        cfg="$(readlink -f -- "${CONFIG_FILE}")"
    elif [[ -f "${DEFAULT_CONFIG_FILE}" ]]; then
        cfg="$(readlink -f -- "${DEFAULT_CONFIG_FILE}")"
    fi
    if [[ -n "${cfg}" ]]; then
        env_line="EnvironmentFile=-${cfg}"
    fi

    run_priv tee "${unit}" >/dev/null <<EOF
[Unit]
Description=Minecraft Server Manager (${SYSTEMD_SERVICE_NAME})
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
User=${RUN_AS_USER}
TimeoutStopSec=$((STOP_TIMEOUT + 15))
${env_line}
ExecStart="${self_path}" start
ExecStop="${self_path}" stop

[Install]
WantedBy=multi-user.target
EOF

    run_priv systemctl daemon-reload
    run_priv systemctl enable "${SYSTEMD_SERVICE_NAME}.service"
    echo "Enabled ${SYSTEMD_SERVICE_NAME}.service (${unit})"
}

print_help() {
    cat <<EOF
Usage: $(basename -- "$0") <command> [args]

Commands:
  start             Start the Minecraft server in a detached screen session
  stop              Gracefully stop the server (fails if STOP_TIMEOUT is exceeded)
  restart           Stop, optionally back up (BACKUP_ON_RESTART=true), and start
  status            Show whether the server screen session is running
  stats             Show status and Java process resource usage
  console           Attach to the live server screen console (Ctrl+A, D to detach)
  cmd <command...>  Send a console command to the running server
  logs [lines]      Print the last N lines of logs/latest.log (default: 100)
  backup            Create a timestamped .tar.gz backup and prune old archives
  update-jar        Download, verify, stop, back up, replace JAR, and restart if running
  install-service   Install and enable a systemd unit for this manager
  help              Show this help message

Configuration:
  Set variables in the environment or in .env (or pass CONFIG_FILE=/path/to/file).
  Key variables: MC_DIR, BACKUP_DIR, SERVER_JAR, MIN_RAM, MAX_RAM, EXTRA_JVM_FLAGS,
                 SCREEN_NAME, KEEP_BACKUPS, STOP_TIMEOUT, START_WAIT, BACKUP_ON_RESTART,
                 WEBHOOK_URL, JAR_DOWNLOAD_URL, JAR_SHA256, SYSTEMD_SERVICE_NAME, RUN_AS_USER
EOF
}

case "${1:-}" in
    start) start_server ;;
    stop) stop_server ;;
    restart)
        stop_server
        if [[ "${BACKUP_ON_RESTART}" == "true" ]]; then
            backup_server
        fi
        start_server
        ;;
    status) status_server ;;
    stats) stats_server ;;
    console) console_attach ;;
    cmd) shift; send_cmd "$@" ;;
    logs) shift; show_logs "${1:-100}" ;;
    backup) backup_server ;;
    update-jar) update_jar ;;
    install-service) install_service ;;
    help|-h|--help) print_help ;;
    *)
        print_help >&2
        exit 1
        ;;
esac
