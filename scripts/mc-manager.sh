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
            MC_DIR|BACKUP_DIR|SERVER_TYPE|SERVER_JAR|MIN_RAM|MAX_RAM|EXTRA_JVM_FLAGS|\
            MC_VERSION|FABRIC_LOADER_VERSION|FABRIC_INSTALLER_VERSION|FABRIC_META_URL|\
            QUILT_META_URL|PAPER_API_URL|PURPUR_API_URL|MOJANG_MANIFEST_URL|\
            FORGE_PROMO_URL|FORGE_MAVEN_URL|NEOFORGE_MAVEN_URL|\
            PUMPKIN_BINARY|PUMPKIN_REPO|\
            SCREEN_NAME|KEEP_BACKUPS|STOP_TIMEOUT|START_WAIT|BACKUP_ON_RESTART|\
            WEBHOOK_URL|JAR_DOWNLOAD_URL|JAR_SHA256|SYSTEMD_SERVICE_NAME|RUN_AS_USER|\
            UI_HOST|UI_PORT|UI_TOKEN)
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
SERVER_TYPE="${SERVER_TYPE:-fabric}"
SERVER_JAR="${SERVER_JAR:-fabric-server-launch.jar}"
MIN_RAM="${MIN_RAM:-2G}"
MAX_RAM="${MAX_RAM:-4G}"
EXTRA_JVM_FLAGS="${EXTRA_JVM_FLAGS:-}"
MC_VERSION="${MC_VERSION:-latest}"
FABRIC_LOADER_VERSION="${FABRIC_LOADER_VERSION:-latest}"
FABRIC_INSTALLER_VERSION="${FABRIC_INSTALLER_VERSION:-latest}"
FABRIC_META_URL="${FABRIC_META_URL:-https://meta.fabricmc.net}"
QUILT_META_URL="${QUILT_META_URL:-https://meta.quiltmc.org}"
PAPER_API_URL="${PAPER_API_URL:-https://fill.papermc.io}"
PURPUR_API_URL="${PURPUR_API_URL:-https://api.purpurmc.org}"
MOJANG_MANIFEST_URL="${MOJANG_MANIFEST_URL:-https://piston-meta.mojang.com/mc/game/version_manifest_v2.json}"
FORGE_PROMO_URL="${FORGE_PROMO_URL:-https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json}"
FORGE_MAVEN_URL="${FORGE_MAVEN_URL:-https://maven.minecraftforge.net}"
NEOFORGE_MAVEN_URL="${NEOFORGE_MAVEN_URL:-https://maven.neoforged.net}"
PUMPKIN_BINARY="${PUMPKIN_BINARY:-pumpkin}"
PUMPKIN_REPO="${PUMPKIN_REPO:-Pumpkin-MC/Pumpkin}"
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
UI_HOST="${UI_HOST:-127.0.0.1}"
UI_PORT="${UI_PORT:-8080}"
UI_TOKEN="${UI_TOKEN:-}"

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

validate_basename() {
    local label="$1"
    local name="$2"
    if [[ -z "${name}" || "${name}" == "." || "${name}" == ".." || "${name}" == */* || "${name}" == *\\* || "${name}" == -* ]]; then
        die "Invalid ${label}: '${name}'."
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

STATE_FILE_NAME=".mc-server-type"
LOADERS_DIR_NAME=".loaders"

register_installed_loader() {
    local stype="$1"
    local sentry="$2"
    local sver="${3:-unknown}"
    mkdir -p -- "${MC_DIR}/${LOADERS_DIR_NAME}"
    printf 'SERVER_TYPE=%s\nSERVER_ENTRY=%s\nLOADER_VERSION=%s\nINSTALLED_AT=%s\n' \
        "${stype}" "${sentry}" "${sver}" "$(date '+%Y-%m-%d %H:%M:%S')" \
        > "${MC_DIR}/${LOADERS_DIR_NAME}/${stype}"
}

write_server_state() {
    local stype="$1"
    local sentry="$2"
    local sver="${3:-}"
    mkdir -p -- "${MC_DIR}"
    printf 'SERVER_TYPE=%s\nSERVER_ENTRY=%s\n' "${stype}" "${sentry}" > "${MC_DIR}/${STATE_FILE_NAME}"
    if [[ -n "${sver}" ]]; then
        register_installed_loader "${stype}" "${sentry}" "${sver}"
    fi
}

read_server_state() {
    ACTIVE_SERVER_TYPE="${SERVER_TYPE}"
    ACTIVE_SERVER_ENTRY="${SERVER_JAR}"
    local sf="${MC_DIR}/${STATE_FILE_NAME}"
    if [[ -f "${sf}" ]]; then
        local line k v
        while IFS= read -r line || [[ -n "${line}" ]]; do
            line="${line%$'\r'}"
            [[ "${line}" == *=* ]] || continue
            k="${line%%=*}"
            v="${line#*=}"
            case "${k}" in
                SERVER_TYPE) ACTIVE_SERVER_TYPE="${v}" ;;
                SERVER_ENTRY) ACTIVE_SERVER_ENTRY="${v}" ;;
            esac
        done < "${sf}"
    fi
    if [[ "${ACTIVE_SERVER_TYPE}" == "pumpkin" && "${ACTIVE_SERVER_ENTRY}" == "${SERVER_JAR}" && ! -f "${sf}" ]]; then
        ACTIVE_SERVER_ENTRY="${PUMPKIN_BINARY}"
    fi
}

start_server() {
    require_cmd screen
    require_uint "START_WAIT" "${START_WAIT}"

    if is_running; then
        echo "Server already running in screen session '${SCREEN_NAME}'."
        return 0
    fi
    [[ -d "${MC_DIR}" ]] || die "Server directory not found: ${MC_DIR}"

    read_server_state
    local stype="${ACTIVE_SERVER_TYPE}"
    local sentry="${ACTIVE_SERVER_ENTRY}"

    if [[ "${stype}" == "pumpkin" ]]; then
        [[ -x "${MC_DIR}/${sentry}" ]] || die "Pumpkin binary not found or not executable: ${MC_DIR}/${sentry}"
        screen -dmS "${SCREEN_NAME}" bash -c 'cd -- "$1" && exec "./$2"' _ \
            "${MC_DIR}" "${sentry}"
    elif [[ "${stype}" == "forge" || "${stype}" == "neoforge" ]]; then
        require_cmd java
        if [[ -f "${MC_DIR}/eula.txt" ]] \
            && grep -qiE '^[[:space:]]*eula[[:space:]]*=[[:space:]]*false' "${MC_DIR}/eula.txt" \
            && ! grep -qiE '^[[:space:]]*eula[[:space:]]*=[[:space:]]*true' "${MC_DIR}/eula.txt"; then
            echo "Warning: ${MC_DIR}/eula.txt has eula=false; the server may exit immediately." >&2
        fi
        if [[ -f "${MC_DIR}/${sentry}" && "${sentry}" == *.txt ]]; then
            screen -dmS "${SCREEN_NAME}" bash -c 'cd -- "$1" && shift && exec java "$@"' _ \
                "${MC_DIR}" "${JVM_FLAGS[@]}" "@${sentry}" nogui
        elif [[ -f "${MC_DIR}/run.sh" ]]; then
            screen -dmS "${SCREEN_NAME}" bash -c 'cd -- "$1" && exec bash ./run.sh nogui' _ \
                "${MC_DIR}"
        else
            die "Forge/NeoForge launcher not found in ${MC_DIR} (expected ${sentry} or run.sh)."
        fi
    else
        require_cmd java
        [[ -f "${MC_DIR}/${sentry}" ]] || die "JAR not found: ${MC_DIR}/${sentry}"
        if [[ -f "${MC_DIR}/eula.txt" ]] \
            && grep -qiE '^[[:space:]]*eula[[:space:]]*=[[:space:]]*false' "${MC_DIR}/eula.txt" \
            && ! grep -qiE '^[[:space:]]*eula[[:space:]]*=[[:space:]]*true' "${MC_DIR}/eula.txt"; then
            echo "Warning: ${MC_DIR}/eula.txt has eula=false; the server may exit immediately." >&2
        fi
        screen -dmS "${SCREEN_NAME}" bash -c 'cd -- "$1" && shift && exec java "$@"' _ \
            "${MC_DIR}" "${JVM_FLAGS[@]}" -jar "${sentry}" nogui
    fi

    if [[ "${START_WAIT}" -gt 0 ]]; then
        sleep "${START_WAIT}"
    fi
    if ! is_running; then
        echo "Error: server failed to stay running. Check ${MC_DIR}/logs/latest.log" >&2
        notify "[Minecraft] '${SCREEN_NAME}' failed to start."
        return 1
    fi

    echo "Server started (${SCREEN_NAME}, ${stype})."
    notify "[Minecraft] '${SCREEN_NAME}' (${stype}) started."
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

    read_server_state
    local entry_re pids
    entry_re="$(escape_ere "${ACTIVE_SERVER_ENTRY}")"
    if [[ "${ACTIVE_SERVER_TYPE}" == "pumpkin" ]]; then
        pids="$(pgrep -d, -f "(^|/)${entry_re}($| )" || true)"
    else
        pids="$(pgrep -d, -f "[j]ava.*${entry_re}" || true)"
    fi
    if [[ -z "${pids}" ]]; then
        echo "No active server process found."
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
    if [[ "${cmd}" =~ [[:cntrl:]] ]]; then
        die "Server command must not contain control characters or newlines."
    fi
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

# Serialize backup and restore against the same backup directory (including CLI
# and web requests). A directory descriptor avoids leaving a stale lock file.
lock_backups() {
    require_cmd flock
    exec {backup_lock_fd}<"${BACKUP_DIR}"
    flock -n "${backup_lock_fd}" || die "Another backup or restore is in progress."
}

backup_server() {
    require_cmd tar
    require_cmd find
    require_cmd sort
    require_uint "KEEP_BACKUPS" "${KEEP_BACKUPS}"
    [[ -d "${MC_DIR}" ]] || die "Server directory not found: ${MC_DIR}"

    mkdir -p -- "${BACKUP_DIR}"
    local backup_lock_fd
    lock_backups
    local file tmp_file tar_status=0 live_backup=0
    local mc_abs backup_abs
    local -a tar_args=()
    mc_abs="$(readlink -f -- "${MC_DIR}")"
    backup_abs="$(readlink -f -- "${BACKUP_DIR}")"
    [[ "${backup_abs}" != "${mc_abs}" ]] || die "BACKUP_DIR must not equal MC_DIR."
    if [[ "${backup_abs}" == "${mc_abs}/"* ]]; then
        local rel_backup="${backup_abs#"${mc_abs}/"}"
        tar_args+=("--exclude=./${rel_backup}" "--exclude=${rel_backup}")
    fi

    # The random suffix prevents backups made in the same second from colliding.
    tmp_file="$(mktemp --suffix=.tar.gz "${BACKUP_DIR}/.mc_backup_$(date +%Y%m%d_%H%M%S)_XXXXXX")"
    file="$(basename -- "${tmp_file}")"
    file="${file#.}"

    _backup_tmp="${tmp_file}"
    _backup_save_paused=0
    cleanup_backup() {
        if [[ "${_backup_save_paused:-0}" -eq 1 ]]; then
            if ! send_screen_cmd "save-on"; then
                echo "Warning: could not send save-on; check the server console." >&2
            fi
            _backup_save_paused=0
        fi
        if [[ -n "${_backup_tmp:-}" && -f "${_backup_tmp}" ]]; then
            rm -f -- "${_backup_tmp}"
        fi
    }
    trap cleanup_backup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM

    if command -v screen >/dev/null 2>&1 && is_running; then
        # Register cleanup BEFORE sending save-off: a failed flush must still
        # restore automatic saving and must not publish an uncertain archive.
        _backup_save_paused=1
        send_screen_cmd "save-off" || die "Could not pause automatic saving."
        send_screen_cmd "save-all flush" || die "Could not request a world flush."
        live_backup=1
        sleep 2
    fi

    if tar -czf "${tmp_file}" "${tar_args[@]}" -C "${MC_DIR}" .; then
        tar_status=0
    else
        tar_status=$?
    fi

    if [[ "${_backup_save_paused}" -eq 1 ]]; then
        send_screen_cmd "save-on" || die "Could not resume automatic saving."
        _backup_save_paused=0
    fi

    # GNU tar exits 1 when files change during a live read; 2+ is a fatal error.
    if [[ "${tar_status}" -eq 1 && "${live_backup}" -eq 1 ]]; then
        echo "Warning: some files changed while backing up the running server." >&2
    elif [[ "${tar_status}" -ne 0 ]]; then
        die "Backup failed (tar exit code ${tar_status})."
    fi

    # Atomically publish without replacing an existing archive, even on collision.
    ln -T -- "${tmp_file}" "${BACKUP_DIR}/${file}"
    rm -f -- "${tmp_file}"
    _backup_tmp=""
    trap - EXIT INT TERM
    prune_backups

    echo "Backup created: ${BACKUP_DIR}/${file}"
    notify "[Minecraft] Backup created: ${file}"
    exec {backup_lock_fd}<&-
}

list_backups() {
    require_cmd find
    require_cmd sort
    [[ -d "${BACKUP_DIR}" ]] || return 0
    local entry path size
    while IFS= read -r -d '' entry; do
        path="${entry#* }"
        size="$(du -h -- "${path}" | awk '{print $1}')"
        printf '%s\t%s\n' "$(basename -- "${path}")" "${size}"
    done < <(find "${BACKUP_DIR}" -maxdepth 1 -type f -name 'mc_backup_*.tar.gz' -printf '%T@ %p\0' | sort -z -rn)
}

restore_backup() {
    require_cmd tar
    local archive="${1:-}"
    [[ -n "${archive}" ]] || die "Usage: $0 restore <backup-filename.tar.gz>"
    validate_basename "backup filename" "${archive}"
    [[ "${archive}" == *.tar.gz ]] || die "Backup filename must end with .tar.gz."

    local full_path="${BACKUP_DIR}/${archive}"
    [[ -f "${full_path}" ]] || die "Backup not found: ${full_path}"
    local backup_lock_fd
    lock_backups
    [[ -f "${full_path}" ]] || die "Backup no longer exists: ${full_path}"

    if command -v screen >/dev/null 2>&1 && is_running; then
        die "Stop the server before restoring a backup."
    fi

    require_cmd python3
    python3 - "${full_path}" <<'PY'
import pathlib
import sys
import tarfile

archive = sys.argv[1]
try:
    with tarfile.open(archive, "r:gz") as tf:
        for member in tf.getmembers():
            path = pathlib.PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"unsafe archive path: {member.name}")
            if not (member.isfile() or member.isdir()):
                raise ValueError(f"unsupported archive entry: {member.name}")
except (OSError, tarfile.TarError, ValueError) as exc:
    raise SystemExit(f"Error: refusing unsafe or invalid backup archive: {exc}")
PY

    mkdir -p -- "${MC_DIR}"
    tar -xzf "${full_path}" --no-same-owner --no-same-permissions -C "${MC_DIR}"
    echo "Restored backup: ${archive} -> ${MC_DIR}"
    notify "[Minecraft] Restored backup: ${archive}"
    exec {backup_lock_fd}<&-
}

resolve_fabric_latest() {
    local endpoint="$1"
    require_cmd curl
    require_cmd python3
    local url="${FABRIC_META_URL%/}${endpoint}"
    curl -fsSL --connect-timeout 10 --max-time 20 "${url}" | python3 -c '
import json, sys
items = json.load(sys.stdin)
for item in items:
    if item.get("stable"):
        print(item["version"])
        raise SystemExit(0)
if items:
    print(items[0]["version"])
    raise SystemExit(0)
raise SystemExit("No versions returned from Fabric Meta API.")
'
}

resolve_fabric_versions() {
    local mc_ver="${1:-${MC_VERSION}}"
    local loader_ver="${2:-${FABRIC_LOADER_VERSION}}"
    local installer_ver="${3:-${FABRIC_INSTALLER_VERSION}}"

    if [[ "${mc_ver}" == "latest" ]]; then
        mc_ver="$(resolve_fabric_latest "/v2/versions/game")"
    fi
    if [[ "${loader_ver}" == "latest" ]]; then
        loader_ver="$(resolve_fabric_latest "/v2/versions/loader")"
    fi
    if [[ "${installer_ver}" == "latest" ]]; then
        installer_ver="$(resolve_fabric_latest "/v2/versions/installer")"
    fi

    for pair in "MC_VERSION:${mc_ver}" "FABRIC_LOADER_VERSION:${loader_ver}" "FABRIC_INSTALLER_VERSION:${installer_ver}"; do
        local label="${pair%%:*}"
        local val="${pair#*:}"
        if [[ ! "${val}" =~ ^[A-Za-z0-9._+-]+$ ]]; then
            die "Invalid ${label}: '${val}'."
        fi
    done

    printf '%s %s %s\n' "${mc_ver}" "${loader_ver}" "${installer_ver}"
}

fabric_jar_url() {
    local mc_ver="$1" loader_ver="$2" installer_ver="$3"
    printf '%s/v2/versions/loader/%s/%s/%s/server/jar\n' \
        "${FABRIC_META_URL%/}" "${mc_ver}" "${loader_ver}" "${installer_ver}"
}

validate_version() {
    local label="$1"
    local val="$2"
    if [[ ! "${val}" =~ ^[A-Za-z0-9._+-]+$ ]]; then
        die "Invalid ${label}: '${val}'."
    fi
}

install_jar_from_url() {
    local url="$1"
    local require_existing_backup="${2:-1}"
    local expected_sha256="${3:-${JAR_SHA256}}"
    local expected_sha1="${4:-}"
    local loader_type="${5:-}"
    local target_entry="${6:-${SERVER_JAR}}"
    local loader_version="${7:-custom}"
    require_cmd curl
    [[ -n "${url}" ]] || die "Download URL is empty."
    [[ "${url}" =~ ^https?:// ]] || die "Download URL must start with http:// or https://."

    mkdir -p -- "${MC_DIR}" "${MC_DIR}/mods"
    if [[ "${loader_type}" == "paper" || "${loader_type}" == "folia" || "${loader_type}" == "purpur" ]]; then
        mkdir -p -- "${MC_DIR}/plugins"
    fi
    TMP_JAR="$(mktemp "${MC_DIR}/.update-${target_entry}.XXXXXX")"
    trap cleanup_tmp_jar EXIT

    echo "Downloading ${url}..."
    curl -fsSL -A "mc-server-manger/2.0 (https://github.com/blo67-source/mc-server-manger)" \
        --connect-timeout 10 "${url}" -o "${TMP_JAR}"
    [[ -s "${TMP_JAR}" ]] || die "Downloaded JAR is empty."

    if [[ -n "${expected_sha256}" ]]; then
        require_cmd sha256sum
        local actual_sha
        actual_sha="$(sha256sum "${TMP_JAR}" | awk '{print $1}')"
        if [[ "${actual_sha,,}" != "${expected_sha256,,}" ]]; then
            die "SHA-256 mismatch (expected ${expected_sha256}, got ${actual_sha})."
        fi
    fi

    if [[ -n "${expected_sha1}" ]] && command -v sha1sum >/dev/null 2>&1; then
        local actual_sha1
        actual_sha1="$(sha1sum "${TMP_JAR}" | awk '{print $1}')"
        if [[ "${actual_sha1,,}" != "${expected_sha1,,}" ]]; then
            die "SHA-1 mismatch (expected ${expected_sha1}, got ${actual_sha1})."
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

    if [[ "${require_existing_backup}" -eq 1 || -f "${MC_DIR}/${target_entry}" ]]; then
        backup_server
    fi

    if [[ -f "${MC_DIR}/${target_entry}" ]]; then
        cp -p -- "${MC_DIR}/${target_entry}" "${MC_DIR}/${target_entry}.bak"
    fi
    mv -f -- "${TMP_JAR}" "${MC_DIR}/${target_entry}"
    TMP_JAR=""
    trap - EXIT

    if [[ -n "${loader_type}" ]]; then
        write_server_state "${loader_type}" "${target_entry}" "${loader_version}"
    fi

    if [[ ! -f "${MC_DIR}/eula.txt" ]]; then
        printf 'eula=false\n' > "${MC_DIR}/eula.txt"
        echo "Created ${MC_DIR}/eula.txt (set eula=true to accept Mojang's EULA before starting)."
    fi

    local label="${loader_type:-server}"
    echo "JAR installed (${label}): ${MC_DIR}/${target_entry}"
    notify "[Minecraft] ${label} JAR '${target_entry}' updated."

    if [[ "${was_running}" -eq 1 ]]; then
        start_server
    fi
}

fabric_install() {
    local versions mc_ver loader_ver installer_ver url
    versions="$(resolve_fabric_versions "${1:-${MC_VERSION}}" "${2:-${FABRIC_LOADER_VERSION}}" "${3:-${FABRIC_INSTALLER_VERSION}}")"
    read -r mc_ver loader_ver installer_ver <<< "${versions}"
    url="$(fabric_jar_url "${mc_ver}" "${loader_ver}" "${installer_ver}")"
    echo "Installing Fabric server (Minecraft ${mc_ver}, Loader ${loader_ver}, Installer ${installer_ver})..."
    install_jar_from_url "${url}" 0 "${JAR_SHA256}" "" "fabric" "${SERVER_JAR}" "${mc_ver} (loader ${loader_ver})"
}

vanilla_install() {
    local mc_ver="${1:-${MC_VERSION}}"
    require_cmd curl
    require_cmd python3
    if [[ "${mc_ver}" != "latest" ]]; then
        validate_version "MC_VERSION" "${mc_ver}"
    fi

    local resolved url sha1
    read -r resolved url sha1 < <(curl -fsSL --connect-timeout 10 --max-time 20 "${MOJANG_MANIFEST_URL}" | python3 - "${mc_ver}" <<'PY'
import json, sys, urllib.request

target = sys.argv[1]
manifest = json.load(sys.stdin)
if target == "latest":
    target = manifest["latest"]["release"]
entry = next((v for v in manifest.get("versions", []) if v.get("id") == target), None)
if not entry:
    raise SystemExit(f"Vanilla version not found: {target}")
req = urllib.request.Request(entry["url"], headers={"User-Agent": "mc-server-manger/2.0"})
with urllib.request.urlopen(req, timeout=20) as resp:
    meta = json.load(resp)
srv = meta.get("downloads", {}).get("server")
if not srv or not srv.get("url"):
    raise SystemExit(f"No server download found for Vanilla {target}")
print(target, srv["url"], srv.get("sha1", ""))
PY
)
    [[ -n "${url}" ]] || die "Failed to resolve Vanilla server download URL."
    echo "Installing Vanilla server (Minecraft ${resolved})..."
    install_jar_from_url "${url}" 0 "${JAR_SHA256}" "${sha1}" "vanilla" "vanilla-server.jar" "${resolved}"
}

papermc_install() {
    local project="$1"
    local mc_ver="${2:-${MC_VERSION}}"
    require_cmd curl
    require_cmd python3
    if [[ "${mc_ver}" != "latest" ]]; then
        validate_version "MC_VERSION" "${mc_ver}"
    fi

    local resolved build_id url sha256
    read -r resolved build_id url sha256 < <(python3 - "${PAPER_API_URL%/}" "${project}" "${mc_ver}" <<'PY'
import json, sys, urllib.request

base, project, target = sys.argv[1], sys.argv[2], sys.argv[3]
ua = {"User-Agent": "mc-server-manger/2.0 (https://github.com/blo67-source/mc-server-manger)"}

def fetch_json(url):
    req = urllib.request.Request(url, headers=ua)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)

if target == "latest":
    proj = fetch_json(f"{base}/v3/projects/{project}/versions")
    versions = proj.get("versions", [])
    if not versions:
        raise SystemExit(f"No versions returned for {project}")
    target = versions[0]["version"]["id"]

builds = fetch_json(f"{base}/v3/projects/{project}/versions/{target}/builds")
if not isinstance(builds, list) or not builds:
    raise SystemExit(f"No builds found for {project} {target}")
# Prefer the newest STABLE build, falling back to the newest build overall.
chosen = next((b for b in builds if b.get("channel") == "STABLE"), builds[0])
dl = chosen.get("downloads", {}).get("server:default")
if not dl or not dl.get("url"):
    raise SystemExit(f"No server:default download found for {project} {target}")
print(target, chosen.get("id", "latest"), dl["url"], dl.get("checksums", {}).get("sha256", ""))
PY
)
    [[ -n "${url}" ]] || die "Failed to resolve ${project} download URL."
    echo "Installing ${project} server (Minecraft ${resolved}, build ${build_id})..."
    install_jar_from_url "${url}" 0 "${JAR_SHA256:-${sha256}}" "" "${project}" "${project}-server.jar" "${resolved} (build ${build_id})"
}

purpur_install() {
    local mc_ver="${1:-${MC_VERSION}}"
    require_cmd curl
    require_cmd python3
    if [[ "${mc_ver}" != "latest" ]]; then
        validate_version "MC_VERSION" "${mc_ver}"
    fi

    if [[ "${mc_ver}" == "latest" ]]; then
        mc_ver="$(curl -fsSL --connect-timeout 10 --max-time 20 "${PURPUR_API_URL%/}/v2/purpur" | python3 -c '
import json, sys
data = json.load(sys.stdin)
versions = data.get("versions", [])
if not versions:
    raise SystemExit("No versions returned from Purpur API.")
print(versions[-1])
')"
    fi
    validate_version "MC_VERSION" "${mc_ver}"
    local url="${PURPUR_API_URL%/}/v2/purpur/${mc_ver}/latest/download"
    echo "Installing Purpur server (Minecraft ${mc_ver})..."
    install_jar_from_url "${url}" 0 "${JAR_SHA256}" "" "purpur" "purpur-server.jar" "${mc_ver}"
}

quilt_install() {
    local mc_ver="${1:-${MC_VERSION}}"
    local loader_ver="${2:-latest}"
    local installer_ver="${3:-latest}"
    require_cmd curl
    require_cmd python3
    require_cmd java

    local resolved_mc resolved_loader resolved_installer installer_url
    read -r resolved_mc resolved_loader resolved_installer installer_url < <(python3 - "${QUILT_META_URL%/}" "${mc_ver}" "${loader_ver}" "${installer_ver}" <<'PY'
import json, sys, urllib.request

base, mc, loader, installer = sys.argv[1:]
ua = {"User-Agent": "mc-server-manger/2.0"}

def fetch_json(url):
    req = urllib.request.Request(url, headers=ua)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)

def pick(items, stable_key="stable"):
    for item in items:
        if item.get(stable_key):
            return item["version"]
    if items:
        return items[0]["version"]
    raise SystemExit("No versions returned from Quilt Meta API.")

if mc == "latest":
    mc = pick(fetch_json(f"{base}/v3/versions/game"))
if loader == "latest":
    loader = pick(fetch_json(f"{base}/v3/versions/loader"))
if installer == "latest":
    inst_items = fetch_json(f"{base}/v3/versions/installer")
    inst_entry = next((i for i in inst_items if i.get("url")), inst_items[0] if inst_items else None)
    if not inst_entry:
        raise SystemExit("No Quilt installer returned.")
    installer = inst_entry["version"]
    inst_url = inst_entry.get("url") or f"https://maven.quiltmc.org/repository/release/org/quiltmc/quilt-installer/{installer}/quilt-installer-{installer}.jar"
else:
    inst_url = f"https://maven.quiltmc.org/repository/release/org/quiltmc/quilt-installer/{installer}/quilt-installer-{installer}.jar"
print(mc, loader, installer, inst_url)
PY
)
    validate_version "MC_VERSION" "${resolved_mc}"
    validate_version "QUILT_LOADER_VERSION" "${resolved_loader}"
    validate_version "QUILT_INSTALLER_VERSION" "${resolved_installer}"

    local was_running=0
    if command -v screen >/dev/null 2>&1 && is_running; then
        was_running=1
        stop_server || die "Aborting Quilt install because the server failed to stop cleanly."
    fi

    mkdir -p -- "${MC_DIR}" "${MC_DIR}/mods"
    local tmp_inst
    tmp_inst="$(mktemp "${MC_DIR}/.quilt-installer-XXXXXX.jar")"
    echo "Downloading Quilt installer ${resolved_installer}..."
    if ! curl -fsSL --connect-timeout 10 "${installer_url}" -o "${tmp_inst}"; then
        rm -f -- "${tmp_inst}"
        die "Failed to download Quilt installer."
    fi

    echo "Running Quilt installer (Minecraft ${resolved_mc}, Loader ${resolved_loader})..."
    if ! java -jar "${tmp_inst}" install server "${resolved_mc}" "${resolved_loader}" --download-server --install-dir="${MC_DIR}"; then
        rm -f -- "${tmp_inst}"
        die "Quilt installer failed."
    fi
    rm -f -- "${tmp_inst}"

    local entry="quilt-server-launch.jar"
    if [[ ! -f "${MC_DIR}/${entry}" && -f "${MC_DIR}/${SERVER_JAR}" ]]; then
        entry="${SERVER_JAR}"
    fi
    write_server_state "quilt" "${entry}" "${resolved_mc} (loader ${resolved_loader})"

    if [[ ! -f "${MC_DIR}/eula.txt" ]]; then
        printf 'eula=false\n' > "${MC_DIR}/eula.txt"
        echo "Created ${MC_DIR}/eula.txt (set eula=true to accept Mojang's EULA before starting)."
    fi
    echo "Quilt server installed (${entry})."
    notify "[Minecraft] Quilt server (${resolved_mc}, ${resolved_loader}) installed."

    if [[ "${was_running}" -eq 1 ]]; then
        start_server
    fi
}

forge_install() {
    local mc_ver="${1:-${MC_VERSION}}"
    local loader_ver="${2:-latest}"
    require_cmd curl
    require_cmd python3
    require_cmd java

    local resolved_mc resolved_build full_ver installer_url
    read -r resolved_mc resolved_build full_ver installer_url < <(python3 - "${FORGE_PROMO_URL}" "${FORGE_MAVEN_URL%/}" "${mc_ver}" "${loader_ver}" <<'PY'
import json, sys, urllib.request

promo_url, maven_base, mc, build = sys.argv[1:]
if build != "latest" and mc != "latest":
    full = f"{mc}-{build}"
    print(mc, build, full, f"{maven_base}/net/minecraftforge/forge/{full}/forge-{full}-installer.jar")
    raise SystemExit(0)

req = urllib.request.Request(promo_url, headers={"User-Agent": "mc-server-manger/2.0"})
with urllib.request.urlopen(req, timeout=20) as resp:
    promos = json.load(resp).get("promos", {})

if mc == "latest":
    candidates = sorted(
        {k.rsplit("-", 1)[0] for k in promos if k.endswith("-recommended") or k.endswith("-latest")},
        key=lambda v: [int(p) if p.isdigit() else 0 for p in v.split(".")],
    )
    if not candidates:
        raise SystemExit("No Forge versions found.")
    mc = candidates[-1]

if build == "latest":
    build = promos.get(f"{mc}-recommended") or promos.get(f"{mc}-latest")
if not build:
    raise SystemExit(f"No Forge build found for Minecraft {mc}.")

full = f"{mc}-{build}"
print(mc, build, full, f"{maven_base}/net/minecraftforge/forge/{full}/forge-{full}-installer.jar")
PY
)
    validate_version "MC_VERSION" "${resolved_mc}"
    validate_version "FORGE_VERSION" "${resolved_build}"

    local was_running=0
    if command -v screen >/dev/null 2>&1 && is_running; then
        was_running=1
        stop_server || die "Aborting Forge install because the server failed to stop cleanly."
    fi

    mkdir -p -- "${MC_DIR}" "${MC_DIR}/mods"
    local tmp_inst
    tmp_inst="$(mktemp "${MC_DIR}/.forge-installer-XXXXXX.jar")"
    echo "Downloading Forge installer (${full_ver})..."
    if ! curl -fsSL --connect-timeout 10 "${installer_url}" -o "${tmp_inst}"; then
        rm -f -- "${tmp_inst}"
        die "Failed to download Forge installer."
    fi

    echo "Running Forge installer (${full_ver})..."
    if ! (cd -- "${MC_DIR}" && java -jar "${tmp_inst}" --installServer); then
        rm -f -- "${tmp_inst}"
        die "Forge installer failed."
    fi
    rm -f -- "${tmp_inst}" "${MC_DIR}"/*.log 2>/dev/null || true

    local entry="libraries/net/minecraftforge/forge/${full_ver}/unix_args.txt"
    if [[ ! -f "${MC_DIR}/${entry}" ]]; then
        entry="$(cd -- "${MC_DIR}" && find libraries/net/minecraftforge/forge -name 'unix_args.txt' 2>/dev/null | sort -V | tail -n 1 || true)"
    fi
    write_server_state "forge" "${entry:-run.sh}" "${full_ver}"

    if [[ ! -f "${MC_DIR}/eula.txt" ]]; then
        printf 'eula=false\n' > "${MC_DIR}/eula.txt"
        echo "Created ${MC_DIR}/eula.txt (set eula=true to accept Mojang's EULA before starting)."
    fi
    echo "Forge server installed (${full_ver})."
    notify "[Minecraft] Forge server (${full_ver}) installed."

    if [[ "${was_running}" -eq 1 ]]; then
        start_server
    fi
}

neoforge_install() {
    local mc_ver="${1:-${MC_VERSION}}"
    local loader_ver="${2:-latest}"
    require_cmd curl
    require_cmd python3
    require_cmd java

    local resolved_ver installer_url
    read -r resolved_ver installer_url < <(python3 - "${NEOFORGE_MAVEN_URL%/}" "${mc_ver}" "${loader_ver}" <<'PY'
import re, sys, urllib.request, xml.etree.ElementTree as ET

maven_base, mc, build = sys.argv[1:]
if build != "latest":
    print(build, f"{maven_base}/releases/net/neoforged/neoforge/{build}/neoforge-{build}-installer.jar")
    raise SystemExit(0)

url = f"{maven_base}/releases/net/neoforged/neoforge/maven-metadata.xml"
req = urllib.request.Request(url, headers={"User-Agent": "mc-server-manger/2.0"})
with urllib.request.urlopen(req, timeout=20) as resp:
    root = ET.fromstring(resp.read())
versions = [el.text.strip() for el in root.findall("./versioning/versions/version") if el.text]
if not versions:
    raise SystemExit("No NeoForge versions found.")

if mc == "latest":
    stable = [v for v in versions if "-beta" not in v and "-alpha" not in v]
    chosen = (stable or versions)[-1]
else:
    prefix = mc[2:] + "." if mc.startswith("1.") else mc + "."
    matched = [v for v in versions if v.startswith(prefix)]
    if not matched:
        raise SystemExit(f"No NeoForge builds found matching Minecraft {mc}.")
    stable = [v for v in matched if "-beta" not in v and "-alpha" not in v]
    chosen = (stable or matched)[-1]

print(chosen, f"{maven_base}/releases/net/neoforged/neoforge/{chosen}/neoforge-{chosen}-installer.jar")
PY
)
    validate_version "NEOFORGE_VERSION" "${resolved_ver}"

    local was_running=0
    if command -v screen >/dev/null 2>&1 && is_running; then
        was_running=1
        stop_server || die "Aborting NeoForge install because the server failed to stop cleanly."
    fi

    mkdir -p -- "${MC_DIR}" "${MC_DIR}/mods"
    local tmp_inst
    tmp_inst="$(mktemp "${MC_DIR}/.neoforge-installer-XXXXXX.jar")"
    echo "Downloading NeoForge installer (${resolved_ver})..."
    if ! curl -fsSL --connect-timeout 10 "${installer_url}" -o "${tmp_inst}"; then
        rm -f -- "${tmp_inst}"
        die "Failed to download NeoForge installer."
    fi

    echo "Running NeoForge installer (${resolved_ver})..."
    if ! (cd -- "${MC_DIR}" && java -jar "${tmp_inst}" --installServer); then
        rm -f -- "${tmp_inst}"
        die "NeoForge installer failed."
    fi
    rm -f -- "${tmp_inst}" "${MC_DIR}"/*.log 2>/dev/null || true

    local entry="libraries/net/neoforged/neoforge/${resolved_ver}/unix_args.txt"
    if [[ ! -f "${MC_DIR}/${entry}" ]]; then
        entry="$(cd -- "${MC_DIR}" && find libraries/net/neoforged/neoforge -name 'unix_args.txt' 2>/dev/null | sort -V | tail -n 1 || true)"
    fi
    write_server_state "neoforge" "${entry:-run.sh}" "${resolved_ver}"

    if [[ ! -f "${MC_DIR}/eula.txt" ]]; then
        printf 'eula=false\n' > "${MC_DIR}/eula.txt"
        echo "Created ${MC_DIR}/eula.txt (set eula=true to accept Mojang's EULA before starting)."
    fi
    echo "NeoForge server installed (${resolved_ver})."
    notify "[Minecraft] NeoForge server (${resolved_ver}) installed."

    if [[ "${was_running}" -eq 1 ]]; then
        start_server
    fi
}

pumpkin_install() {
    local requested_ver="${1:-latest}"
    require_cmd curl
    require_cmd python3

    local arch asset_name
    arch="$(uname -m)"
    case "${arch}" in
        x86_64|amd64) asset_name="pumpkin-X64-Linux" ;;
        aarch64|arm64) asset_name="pumpkin-ARM64-Linux" ;;
        *) die "Unsupported architecture for Pumpkin prebuilt binary: ${arch}" ;;
    esac

    local tag dl_url checksum_url
    read -r tag dl_url checksum_url < <(python3 - "${PUMPKIN_REPO}" "${requested_ver}" "${asset_name}" <<'PY'
import json, sys, urllib.request

repo, target, asset_name = sys.argv[1:]
api = f"https://api.github.com/repos/{repo}/releases?per_page=20"
req = urllib.request.Request(api, headers={
    "User-Agent": "mc-server-manger/2.0",
    "Accept": "application/vnd.github+json",
})
with urllib.request.urlopen(req, timeout=20) as resp:
    releases = json.load(resp)

chosen = None
if target == "latest":
    chosen = next((r for r in releases if not r.get("prerelease") and not r.get("draft")), None)
    if not chosen and releases:
        chosen = releases[0]
else:
    chosen = next((r for r in releases if r.get("tag_name") == target), None)
    if not chosen:
        chosen = next((r for r in releases if target in r.get("tag_name", "")), None)
if not chosen:
    raise SystemExit(f"Pumpkin release not found: {target}")

assets = {a["name"]: a["browser_download_url"] for a in chosen.get("assets", [])}
dl = assets.get(asset_name)
if not dl:
    raise SystemExit(f"Asset '{asset_name}' not found in Pumpkin release {chosen.get('tag_name')}")
print(chosen["tag_name"], dl, assets.get("checksums.sha256", ""))
PY
)
    [[ -n "${dl_url}" ]] || die "Failed to resolve Pumpkin download URL."

    mkdir -p -- "${MC_DIR}" "${MC_DIR}/plugins"
    TMP_JAR="$(mktemp "${MC_DIR}/.update-${PUMPKIN_BINARY}.XXXXXX")"
    trap cleanup_tmp_jar EXIT

    echo "Downloading Pumpkin ${tag} (${asset_name})..."
    curl -fsSL -A "mc-server-manger/2.0" --connect-timeout 10 "${dl_url}" -o "${TMP_JAR}"
    [[ -s "${TMP_JAR}" ]] || die "Downloaded Pumpkin binary is empty."

    local expected_sha="${JAR_SHA256}"
    if [[ -z "${expected_sha}" && -n "${checksum_url}" ]]; then
        expected_sha="$(curl -fsSL -A "mc-server-manger/2.0" --connect-timeout 10 --max-time 15 "${checksum_url}" 2>/dev/null \
            | awk -v name="${asset_name}" '$2 == name || $2 == ("*" name) { print $1; exit }' || true)"
    fi
    if [[ -n "${expected_sha}" ]] && command -v sha256sum >/dev/null 2>&1; then
        local actual_sha
        actual_sha="$(sha256sum "${TMP_JAR}" | awk '{print $1}')"
        if [[ "${actual_sha,,}" != "${expected_sha,,}" ]]; then
            die "SHA-256 mismatch for Pumpkin (expected ${expected_sha}, got ${actual_sha})."
        fi
    fi

    local was_running=0
    if command -v screen >/dev/null 2>&1 && is_running; then
        was_running=1
        stop_server || die "Aborting Pumpkin update because the server failed to stop cleanly."
    fi

    if [[ -f "${MC_DIR}/${PUMPKIN_BINARY}" ]]; then
        backup_server
        cp -p -- "${MC_DIR}/${PUMPKIN_BINARY}" "${MC_DIR}/${PUMPKIN_BINARY}.bak"
    fi

    chmod +x "${TMP_JAR}"
    mv -f -- "${TMP_JAR}" "${MC_DIR}/${PUMPKIN_BINARY}"
    TMP_JAR=""
    trap - EXIT

    write_server_state "pumpkin" "${PUMPKIN_BINARY}" "${tag}"
    echo "Pumpkin installed (${tag}, no Java required): ${MC_DIR}/${PUMPKIN_BINARY}"
    notify "[Minecraft] Pumpkin ${tag} installed."

    if [[ "${was_running}" -eq 1 ]]; then
        start_server
    fi
}

list_loaders() {
    if [[ "${1:-}" == "installed" ]]; then
        read_server_state
        local found=0
        if [[ -d "${MC_DIR}/${LOADERS_DIR_NAME}" ]]; then
            local f ltype lentry lver line k v mark
            for f in "${MC_DIR}/${LOADERS_DIR_NAME}"/*; do
                [[ -f "${f}" ]] || continue
                ltype="" lentry="" lver=""
                while IFS= read -r line || [[ -n "${line}" ]]; do
                    line="${line%$'\r'}"
                    [[ "${line}" == *=* ]] || continue
                    k="${line%%=*}"
                    v="${line#*=}"
                    case "${k}" in
                        SERVER_TYPE) ltype="${v}" ;;
                        SERVER_ENTRY) lentry="${v}" ;;
                        LOADER_VERSION) lver="${v}" ;;
                    esac
                done < "${f}"
                [[ -n "${ltype}" ]] || continue
                found=1
                mark=" "
                [[ "${ltype}" == "${ACTIVE_SERVER_TYPE}" ]] && mark="*"
                printf '%s %-10s %-24s %s\n' "${mark}" "${ltype}" "${lver:-unknown}" "${lentry}"
            done
        fi
        if [[ "${found}" -eq 0 ]]; then
            echo "No loaders registered in ${MC_DIR}/${LOADERS_DIR_NAME}."
        fi
        return 0
    fi
    cat <<'EOF'
Supported server types / loaders:
  fabric     Fabric modded server (meta.fabricmc.net)
  quilt      Quilt modded server (meta.quiltmc.org)
  vanilla    Official Mojang Vanilla server (piston-meta.mojang.com)
  paper      Paper high-performance plugin server (fill.papermc.io v3)
  folia      Folia multithreaded plugin server (fill.papermc.io v3)
  purpur     Purpur configurable Paper fork (api.purpurmc.org v2)
  forge      Minecraft Forge modded server (files.minecraftforge.net)
  neoforge   NeoForge modded server (maven.neoforged.net)
  pumpkin    Pumpkin fast Rust native server — no Java required (Pumpkin-MC/Pumpkin)
EOF
}

switch_loader() {
    local target="${1:-}"
    [[ -n "${target}" ]] || die "Usage: $0 switch <fabric|quilt|vanilla|paper|folia|purpur|forge|neoforge|pumpkin>"
    target="${target,,}"
    case "${target}" in
        fabric|quilt|vanilla|paper|folia|purpur|forge|neoforge|pumpkin) ;;
        *) die "Unknown server type '${target}'." ;;
    esac

    if command -v screen >/dev/null 2>&1 && is_running; then
        die "Stop the server before switching loaders."
    fi

    local reg_file="${MC_DIR}/${LOADERS_DIR_NAME}/${target}"
    local entry=""
    if [[ -f "${reg_file}" ]]; then
        local line k v
        while IFS= read -r line || [[ -n "${line}" ]]; do
            line="${line%$'\r'}"
            [[ "${line}" == *=* ]] || continue
            k="${line%%=*}"
            v="${line#*=}"
            [[ "${k}" == "SERVER_ENTRY" ]] && entry="${v}"
        done < "${reg_file}"
    fi

    if [[ -z "${entry}" ]]; then
        case "${target}" in
            fabric) [[ -f "${MC_DIR}/${SERVER_JAR}" ]] && entry="${SERVER_JAR}" ;;
            quilt) [[ -f "${MC_DIR}/quilt-server-launch.jar" ]] && entry="quilt-server-launch.jar" ;;
            pumpkin) [[ -x "${MC_DIR}/${PUMPKIN_BINARY}" ]] && entry="${PUMPKIN_BINARY}" ;;
            vanilla|paper|folia|purpur)
                [[ -f "${MC_DIR}/${target}-server.jar" ]] && entry="${target}-server.jar"
                ;;
            forge)
                entry="$(cd -- "${MC_DIR}" 2>/dev/null && find libraries/net/minecraftforge/forge -name 'unix_args.txt' 2>/dev/null | sort -V | tail -n 1 || true)"
                ;;
            neoforge)
                entry="$(cd -- "${MC_DIR}" 2>/dev/null && find libraries/net/neoforged/neoforge -name 'unix_args.txt' 2>/dev/null | sort -V | tail -n 1 || true)"
                ;;
        esac
    fi

    [[ -n "${entry}" ]] || die "Loader '${target}' is not installed in ${MC_DIR}. Run: $0 install ${target}"
    if [[ "${target}" == "pumpkin" ]]; then
        [[ -x "${MC_DIR}/${entry}" ]] || die "Pumpkin binary not found or not executable: ${MC_DIR}/${entry}"
    else
        [[ -f "${MC_DIR}/${entry}" ]] || die "Loader entry not found: ${MC_DIR}/${entry}"
    fi

    write_server_state "${target}" "${entry}"
    if [[ ! -f "${reg_file}" ]]; then
        register_installed_loader "${target}" "${entry}" "detected"
    fi
    echo "Switched active loader to '${target}' (${entry})."
}

get_active_world() {
    local props="${MC_DIR}/server.properties"
    if [[ -f "${props}" ]]; then
        local val
        val="$(awk -F= '/^[[:space:]]*level-name[[:space:]]*=/{sub(/^[[:space:]]*level-name[[:space:]]*=[[:space:]]*/, ""); sub(/\r$/, ""); print; exit}' "${props}")"
        if [[ -n "${val}" ]]; then
            printf '%s\n' "${val}"
            return 0
        fi
    fi
    printf 'world\n'
}

set_server_property() {
    local key="$1"
    local val="$2"
    local props="${MC_DIR}/server.properties"
    mkdir -p -- "${MC_DIR}"
    python3 - "${props}" "${key}" "${val}" <<'PY'
import pathlib, sys

props_path = pathlib.Path(sys.argv[1])
key, val = sys.argv[2], sys.argv[3]
lines = props_path.read_text(encoding="utf-8", errors="ignore").splitlines() if props_path.is_file() else []
out = []
found = False
for line in lines:
    if line.lstrip().startswith("#") or "=" not in line:
        out.append(line)
        continue
    k, _ = line.split("=", 1)
    if k.strip() == key:
        if not found:
            out.append(f"{key}={val}")
            found = True
    else:
        out.append(line)
if not found:
    out.append(f"{key}={val}")
props_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
}

world_cmd() {
    local action="${1:-list}"
    shift || true
    case "${action}" in
        list)
            local active
            active="$(get_active_world)"
            echo "Active world: ${active}"
            [[ -d "${MC_DIR}" ]] || return 0
            local d name size mark
            while IFS= read -r -d '' d; do
                name="$(basename -- "${d}")"
                if [[ -f "${d}/level.dat" || "${name}" == "${active}" ]]; then
                    size="$(du -sh -- "${d}" 2>/dev/null | awk '{print $1}')"
                    mark=" "
                    [[ "${name}" == "${active}" ]] && mark="*"
                    printf '%s %-24s %s\n' "${mark}" "${name}" "${size:-0}"
                fi
            done < <(find "${MC_DIR}" -mindepth 1 -maxdepth 1 -type d ! -name '.*' ! -name 'logs' ! -name 'mods' ! -name 'plugins' ! -name 'config' ! -name 'libraries' ! -name 'versions' -print0 | sort -z)
            ;;
        use|select)
            local name="${1:-}"
            validate_basename "world name" "${name}"
            if [[ ! "${name}" =~ ^[A-Za-z0-9._+-][A-Za-z0-9._+\ -]*$ ]]; then
                die "Invalid world name: '${name}'."
            fi
            if command -v screen >/dev/null 2>&1 && is_running; then
                die "Stop the server before switching worlds."
            fi
            mkdir -p -- "${MC_DIR}/${name}"
            set_server_property "level-name" "${name}"
            echo "Active world set to '${name}'."
            ;;
        create)
            local name="${1:-}"
            local seed="${2:-}"
            validate_basename "world name" "${name}"
            if [[ ! "${name}" =~ ^[A-Za-z0-9._+-][A-Za-z0-9._+\ -]*$ ]]; then
                die "Invalid world name: '${name}'."
            fi
            if command -v screen >/dev/null 2>&1 && is_running; then
                die "Stop the server before creating/activating a new world."
            fi
            mkdir -p -- "${MC_DIR}/${name}"
            set_server_property "level-name" "${name}"
            if [[ -n "${seed}" ]]; then
                if [[ "${seed}" =~ [[:cntrl:]] ]]; then
                    die "Seed must not contain control characters."
                fi
                set_server_property "level-seed" "${seed}"
            fi
            echo "Created and activated world '${name}'."
            ;;
        *)
            die "Usage: $0 world {list|use <name>|create <name> [seed]}"
            ;;
    esac
}

install_server() {
    local stype="${1:-${SERVER_TYPE}}"
    shift || true
    case "${stype,,}" in
        fabric) fabric_install "${1:-${MC_VERSION}}" "${2:-${FABRIC_LOADER_VERSION}}" "${3:-${FABRIC_INSTALLER_VERSION}}" ;;
        quilt) quilt_install "${1:-${MC_VERSION}}" "${2:-latest}" "${3:-latest}" ;;
        vanilla) vanilla_install "${1:-${MC_VERSION}}" ;;
        paper) papermc_install "paper" "${1:-${MC_VERSION}}" ;;
        folia) papermc_install "folia" "${1:-${MC_VERSION}}" ;;
        purpur) purpur_install "${1:-${MC_VERSION}}" ;;
        forge) forge_install "${1:-${MC_VERSION}}" "${2:-latest}" ;;
        neoforge) neoforge_install "${1:-${MC_VERSION}}" "${2:-latest}" ;;
        pumpkin) pumpkin_install "${1:-latest}" ;;
        *) die "Unknown server type '${stype}'. Supported: fabric, quilt, vanilla, paper, folia, purpur, forge, neoforge, pumpkin" ;;
    esac
}

mods_cmd() {
    local action="${1:-list}"
    shift || true
    local mods_dir="${MC_DIR}/mods"

    case "${action}" in
        list)
            [[ -d "${mods_dir}" ]] || return 0
            local f base status size
            while IFS= read -r -d '' f; do
                base="$(basename -- "${f}")"
                size="$(du -h -- "${f}" | awk '{print $1}')"
                if [[ "${base}" == *.jar.disabled ]]; then
                    status="disabled"
                else
                    status="enabled"
                fi
                printf '%-10s %-8s %s\n' "${status}" "${size}" "${base}"
            done < <(find "${mods_dir}" -maxdepth 1 -type f \( -name '*.jar' -o -name '*.jar.disabled' \) -print0 | sort -z)
            ;;
        add)
            local source="${1:-}"
            [[ -n "${source}" ]] || die "Usage: $0 mods add <local-file.jar|https://...>"
            mkdir -p -- "${mods_dir}"
            local dest_name tmp_mod
            if [[ "${source}" =~ ^https?:// ]]; then
                require_cmd curl
                local clean_url="${source%%#*}"
                clean_url="${clean_url%%\?*}"
                dest_name="$(basename -- "${clean_url}")"
                validate_basename "mod filename" "${dest_name}"
                [[ "${dest_name}" == *.jar ]] || die "URL must point to a .jar file."
                [[ ! -e "${mods_dir}/${dest_name}" ]] || die "Mod already exists: ${dest_name} (remove it first to replace it)."
                tmp_mod="$(mktemp "${mods_dir}/.mod-XXXXXX.jar")"
                if ! curl -fsSL --connect-timeout 10 "${source}" -o "${tmp_mod}"; then
                    rm -f -- "${tmp_mod}"
                    die "Failed to download mod from ${source}."
                fi
            else
                [[ -f "${source}" ]] || die "Mod file not found: ${source}"
                dest_name="$(basename -- "${source}")"
                validate_basename "mod filename" "${dest_name}"
                [[ "${dest_name}" == *.jar ]] || die "Mod file must end with .jar."
                [[ ! -e "${mods_dir}/${dest_name}" ]] || die "Mod already exists: ${dest_name} (remove it first to replace it)."
                tmp_mod="$(mktemp "${mods_dir}/.mod-XXXXXX.jar")"
                cp -- "${source}" "${tmp_mod}"
            fi
            if command -v unzip >/dev/null 2>&1 && ! unzip -tq "${tmp_mod}" >/dev/null 2>&1; then
                rm -f -- "${tmp_mod}"
                die "File is not a valid JAR/ZIP archive."
            fi
            if ! ln -- "${tmp_mod}" "${mods_dir}/${dest_name}"; then
                rm -f -- "${tmp_mod}"
                die "Could not install mod (the destination may already exist): ${dest_name}"
            fi
            rm -f -- "${tmp_mod}"
            echo "Installed mod: ${mods_dir}/${dest_name}"
            ;;
        enable)
            local name="${1:-}"
            validate_basename "mod filename" "${name}"
            local target="${name}"
            if [[ "${target}" == *.jar ]]; then
                target="${target}.disabled"
            elif [[ "${target}" != *.jar.disabled ]]; then
                target="${target}.jar.disabled"
            fi
            [[ -f "${mods_dir}/${target}" ]] || die "Disabled mod not found: ${target}"
            local enabled="${target%.disabled}"
            [[ ! -e "${mods_dir}/${enabled}" ]] || die "Enabled mod already exists: ${enabled}"
            mv -- "${mods_dir}/${target}" "${mods_dir}/${enabled}"
            echo "Enabled mod: ${enabled}"
            ;;
        disable)
            local name="${1:-}"
            validate_basename "mod filename" "${name}"
            local target="${name}"
            [[ "${target}" == *.jar ]] || target="${target}.jar"
            [[ -f "${mods_dir}/${target}" ]] || die "Enabled mod not found: ${target}"
            [[ ! -e "${mods_dir}/${target}.disabled" ]] || die "Disabled mod already exists: ${target}.disabled"
            mv -- "${mods_dir}/${target}" "${mods_dir}/${target}.disabled"
            echo "Disabled mod: ${target}.disabled"
            ;;
        remove|rm)
            local name="${1:-}"
            validate_basename "mod filename" "${name}"
            [[ "${name}" == *.jar || "${name}" == *.jar.disabled ]] || die "Specify full mod filename (.jar or .jar.disabled)."
            [[ -f "${mods_dir}/${name}" ]] || die "Mod not found: ${name}"
            rm -f -- "${mods_dir}/${name}"
            echo "Removed mod: ${name}"
            ;;
        *)
            die "Usage: $0 mods {list|add <path|url>|enable <name>|disable <name>|remove <name>}"
            ;;
    esac
}

TMP_JAR=""
cleanup_tmp_jar() {
    if [[ -n "${TMP_JAR}" && -f "${TMP_JAR}" ]]; then
        rm -f -- "${TMP_JAR}"
    fi
}

update_jar() {
    local url="${JAR_DOWNLOAD_URL}"
    if [[ -n "${url}" ]]; then
        install_jar_from_url "${url}" 1
        return
    fi
    read_server_state
    local stype="${ACTIVE_SERVER_TYPE}"
    if [[ "${stype}" == "fabric" ]]; then
        local versions mc_ver loader_ver installer_ver
        versions="$(resolve_fabric_versions "${MC_VERSION}" "${FABRIC_LOADER_VERSION}" "${FABRIC_INSTALLER_VERSION}")"
        read -r mc_ver loader_ver installer_ver <<< "${versions}"
        url="$(fabric_jar_url "${mc_ver}" "${loader_ver}" "${installer_ver}")"
        echo "Updating Fabric server (Minecraft ${mc_ver}, Loader ${loader_ver}, Installer ${installer_ver})..."
        install_jar_from_url "${url}" 1 "${JAR_SHA256}" "" "fabric"
    else
        install_server "${stype}" "${MC_VERSION}"
    fi
}

launch_ui() {
    require_cmd python3
    local ui_script="${SCRIPT_DIR}/mc-ui.py"
    [[ -f "${ui_script}" ]] || die "UI script not found: ${ui_script}"
    local active_cfg="${CONFIG_FILE:-${DEFAULT_CONFIG_FILE}}"
    exec env \
        MC_MANAGER_SCRIPT="${SCRIPT_DIR}/$(basename -- "$0")" \
        MC_CONFIG_FILE="${active_cfg}" \
        MC_DIR="${MC_DIR}" \
        BACKUP_DIR="${BACKUP_DIR}" \
        SERVER_TYPE="${SERVER_TYPE}" \
        SERVER_JAR="${SERVER_JAR}" \
        MIN_RAM="${MIN_RAM}" \
        MAX_RAM="${MAX_RAM}" \
        EXTRA_JVM_FLAGS="${EXTRA_JVM_FLAGS}" \
        MC_VERSION="${MC_VERSION}" \
        FABRIC_LOADER_VERSION="${FABRIC_LOADER_VERSION}" \
        FABRIC_INSTALLER_VERSION="${FABRIC_INSTALLER_VERSION}" \
        FABRIC_META_URL="${FABRIC_META_URL}" \
        QUILT_META_URL="${QUILT_META_URL}" \
        PAPER_API_URL="${PAPER_API_URL}" \
        PURPUR_API_URL="${PURPUR_API_URL}" \
        MOJANG_MANIFEST_URL="${MOJANG_MANIFEST_URL}" \
        FORGE_PROMO_URL="${FORGE_PROMO_URL}" \
        FORGE_MAVEN_URL="${FORGE_MAVEN_URL}" \
        NEOFORGE_MAVEN_URL="${NEOFORGE_MAVEN_URL}" \
        PUMPKIN_BINARY="${PUMPKIN_BINARY}" \
        PUMPKIN_REPO="${PUMPKIN_REPO}" \
        SCREEN_NAME="${SCREEN_NAME}" \
        KEEP_BACKUPS="${KEEP_BACKUPS}" \
        STOP_TIMEOUT="${STOP_TIMEOUT}" \
        START_WAIT="${START_WAIT}" \
        BACKUP_ON_RESTART="${BACKUP_ON_RESTART}" \
        WEBHOOK_URL="${WEBHOOK_URL}" \
        JAR_SHA256="${JAR_SHA256}" \
        SYSTEMD_SERVICE_NAME="${SYSTEMD_SERVICE_NAME}" \
        UI_HOST="${UI_HOST}" \
        UI_PORT="${UI_PORT}" \
        UI_TOKEN="${UI_TOKEN}" \
        python3 "${ui_script}"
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
  start                                    Start the configured server in a detached screen session
  stop                                     Gracefully stop the server (fails if STOP_TIMEOUT is exceeded)
  restart                                  Stop, optionally back up (BACKUP_ON_RESTART=true), and start
  status                                   Show whether the server screen session is running
  stats                                    Show status and server process resource usage
  console                                  Attach to the live server screen console (Ctrl+A, D to detach)
  cmd <command...>                         Send a console command to the running server
  logs [lines]                             Print the last N lines of logs/latest.log (default: 100)
  backup                                   Create a timestamped .tar.gz backup and prune old archives
  backups                                  List existing backup archives (newest first)
  restore <backup.tar.gz>                  Restore a backup archive (server must be stopped)
  loaders [installed]                      List supported loaders (or installed loaders on disk)
  install <type> [mc] [loader] [installer] Install a server loader: fabric, quilt, vanilla, paper,
                                           folia, purpur, forge, neoforge, or pumpkin
  switch <type>                            Switch active loader without deleting other installed ones
  fabric-install [mc] [loader] [installer] Alias for: install fabric [mc] [loader] [installer]
  update-jar                               Update active server loader (or JAR_DOWNLOAD_URL if set)
  world <list|use <name>|create <name>>    List, switch, or create Minecraft worlds
  mods <list|add|enable|disable|remove>    Manage mods in \${MC_DIR}/mods
  ui                                       Launch the web dashboard (UI_HOST:UI_PORT)
  install-service                          Install and enable a systemd unit for this manager
  help                                     Show this help message

Configuration:
  Set variables in the environment or in .env (or pass CONFIG_FILE=/path/to/file).
  Key variables: MC_DIR, BACKUP_DIR, SERVER_TYPE, SERVER_JAR, PUMPKIN_BINARY, PUMPKIN_REPO,
                 MIN_RAM, MAX_RAM, EXTRA_JVM_FLAGS, MC_VERSION, FABRIC_LOADER_VERSION,
                 FABRIC_INSTALLER_VERSION, FABRIC_META_URL, QUILT_META_URL, PAPER_API_URL,
                 PURPUR_API_URL, MOJANG_MANIFEST_URL, FORGE_PROMO_URL, FORGE_MAVEN_URL,
                 NEOFORGE_MAVEN_URL, SCREEN_NAME, KEEP_BACKUPS, STOP_TIMEOUT, START_WAIT,
                 BACKUP_ON_RESTART, WEBHOOK_URL, JAR_DOWNLOAD_URL, JAR_SHA256,
                 SYSTEMD_SERVICE_NAME, RUN_AS_USER, UI_HOST, UI_PORT, UI_TOKEN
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
    backups) list_backups ;;
    restore) shift; restore_backup "${1:-}" ;;
    loaders) shift; list_loaders "${1:-}" ;;
    install) shift; install_server "$@" ;;
    switch) shift; switch_loader "${1:-}" ;;
    fabric-install) shift; fabric_install "${1:-${MC_VERSION}}" "${2:-${FABRIC_LOADER_VERSION}}" "${3:-${FABRIC_INSTALLER_VERSION}}" ;;
    update-jar) update_jar ;;
    world|worlds) shift; world_cmd "$@" ;;
    mods) shift; mods_cmd "$@" ;;
    ui) launch_ui ;;
    install-service) install_service ;;
    help|-h|--help) print_help ;;
    *)
        print_help >&2
        exit 1
        ;;
esac
