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
            MC_VERSION|FABRIC_LOADER_VERSION|FABRIC_INSTALLER_VERSION|FABRIC_META_URL|\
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
SERVER_JAR="${SERVER_JAR:-fabric-server-launch.jar}"
MIN_RAM="${MIN_RAM:-2G}"
MAX_RAM="${MAX_RAM:-4G}"
EXTRA_JVM_FLAGS="${EXTRA_JVM_FLAGS:-}"
MC_VERSION="${MC_VERSION:-latest}"
FABRIC_LOADER_VERSION="${FABRIC_LOADER_VERSION:-latest}"
FABRIC_INSTALLER_VERSION="${FABRIC_INSTALLER_VERSION:-latest}"
FABRIC_META_URL="${FABRIC_META_URL:-https://meta.fabricmc.net}"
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

backup_server() {
    require_cmd tar
    require_cmd find
    require_cmd sort
    require_uint "KEEP_BACKUPS" "${KEEP_BACKUPS}"
    [[ -d "${MC_DIR}" ]] || die "Server directory not found: ${MC_DIR}"

    mkdir -p -- "${BACKUP_DIR}"
    local file tmp_file tar_status=0 save_paused=0
    local mc_abs backup_abs
    local -a tar_args=()
    mc_abs="$(readlink -f -- "${MC_DIR}")"
    backup_abs="$(readlink -f -- "${BACKUP_DIR}")"
    if [[ "${backup_abs}" == "${mc_abs}/"* ]]; then
        local rel_backup="${backup_abs#"${mc_abs}/"}"
        tar_args+=("--exclude=./${rel_backup}" "--exclude=${rel_backup}")
    fi

    file="mc_backup_$(date +%Y%m%d_%H%M%S).tar.gz"
    tmp_file="${BACKUP_DIR}/.${file}.tmp"

    _backup_tmp="${tmp_file}"
    _backup_save_paused=0
    cleanup_backup() {
        if [[ "${_backup_save_paused:-0}" -eq 1 ]]; then
            send_screen_cmd "save-on" || true
            _backup_save_paused=0
        fi
        if [[ -n "${_backup_tmp:-}" && -f "${_backup_tmp}" ]]; then
            rm -f -- "${_backup_tmp}"
        fi
    }
    trap cleanup_backup EXIT INT TERM

    if command -v screen >/dev/null 2>&1 && is_running; then
        if send_screen_cmd "save-off" && send_screen_cmd "save-all flush"; then
            save_paused=1
            _backup_save_paused=1
            sleep 2
        fi
    fi

    if tar -czf "${tmp_file}" "${tar_args[@]}" -C "${MC_DIR}" .; then
        tar_status=0
    else
        tar_status=$?
    fi

    if [[ "${save_paused}" -eq 1 ]]; then
        send_screen_cmd "save-on" || true
        _backup_save_paused=0
    fi

    # GNU tar exits 1 when files change during a live read; 2+ is a fatal error.
    if [[ "${tar_status}" -eq 1 && "${save_paused}" -eq 1 ]]; then
        echo "Warning: some files changed while backing up the running server." >&2
    elif [[ "${tar_status}" -ne 0 ]]; then
        rm -f -- "${tmp_file}"
        _backup_tmp=""
        trap - EXIT INT TERM
        die "Backup failed (tar exit code ${tar_status})."
    fi

    mv -f -- "${tmp_file}" "${BACKUP_DIR}/${file}"
    _backup_tmp=""
    trap - EXIT INT TERM
    prune_backups

    echo "Backup created: ${BACKUP_DIR}/${file}"
    notify "[Minecraft] Backup created: ${file}"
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

install_jar_from_url() {
    local url="$1"
    local require_existing_backup="${2:-1}"
    require_cmd curl
    [[ -n "${url}" ]] || die "Download URL is empty."
    [[ "${url}" =~ ^https?:// ]] || die "Download URL must start with http:// or https://."

    mkdir -p -- "${MC_DIR}" "${MC_DIR}/mods"
    TMP_JAR="$(mktemp "${MC_DIR}/.update-${SERVER_JAR}.XXXXXX")"
    trap cleanup_tmp_jar EXIT

    echo "Downloading ${url}..."
    curl -fsSL --connect-timeout 10 "${url}" -o "${TMP_JAR}"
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

    if [[ "${require_existing_backup}" -eq 1 || -f "${MC_DIR}/${SERVER_JAR}" ]]; then
        backup_server
    fi

    if [[ -f "${MC_DIR}/${SERVER_JAR}" ]]; then
        cp -p -- "${MC_DIR}/${SERVER_JAR}" "${MC_DIR}/${SERVER_JAR}.bak"
    fi
    mv -f -- "${TMP_JAR}" "${MC_DIR}/${SERVER_JAR}"
    TMP_JAR=""
    trap - EXIT

    if [[ ! -f "${MC_DIR}/eula.txt" ]]; then
        printf 'eula=false\n' > "${MC_DIR}/eula.txt"
        echo "Created ${MC_DIR}/eula.txt (set eula=true to accept Mojang's EULA before starting)."
    fi

    echo "JAR installed: ${MC_DIR}/${SERVER_JAR}"
    notify "[Minecraft] Fabric JAR '${SERVER_JAR}' updated."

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
    install_jar_from_url "${url}" 0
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
    if [[ -z "${url}" ]]; then
        local versions mc_ver loader_ver installer_ver
        versions="$(resolve_fabric_versions "${MC_VERSION}" "${FABRIC_LOADER_VERSION}" "${FABRIC_INSTALLER_VERSION}")"
        read -r mc_ver loader_ver installer_ver <<< "${versions}"
        url="$(fabric_jar_url "${mc_ver}" "${loader_ver}" "${installer_ver}")"
        echo "Updating Fabric server (Minecraft ${mc_ver}, Loader ${loader_ver}, Installer ${installer_ver})..."
    fi
    install_jar_from_url "${url}" 1
}

launch_ui() {
    require_cmd python3
    local ui_script="${SCRIPT_DIR}/mc-ui.py"
    [[ -f "${ui_script}" ]] || die "UI script not found: ${ui_script}"
    exec env \
        MC_MANAGER_SCRIPT="${SCRIPT_DIR}/$(basename -- "$0")" \
        MC_DIR="${MC_DIR}" \
        BACKUP_DIR="${BACKUP_DIR}" \
        SERVER_JAR="${SERVER_JAR}" \
        MIN_RAM="${MIN_RAM}" \
        MAX_RAM="${MAX_RAM}" \
        EXTRA_JVM_FLAGS="${EXTRA_JVM_FLAGS}" \
        MC_VERSION="${MC_VERSION}" \
        FABRIC_LOADER_VERSION="${FABRIC_LOADER_VERSION}" \
        FABRIC_INSTALLER_VERSION="${FABRIC_INSTALLER_VERSION}" \
        FABRIC_META_URL="${FABRIC_META_URL}" \
        SCREEN_NAME="${SCREEN_NAME}" \
        KEEP_BACKUPS="${KEEP_BACKUPS}" \
        STOP_TIMEOUT="${STOP_TIMEOUT}" \
        START_WAIT="${START_WAIT}" \
        BACKUP_ON_RESTART="${BACKUP_ON_RESTART}" \
        WEBHOOK_URL="${WEBHOOK_URL}" \
        JAR_SHA256="${JAR_SHA256}" \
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
  start                                    Start the Fabric server in a detached screen session
  stop                                     Gracefully stop the server (fails if STOP_TIMEOUT is exceeded)
  restart                                  Stop, optionally back up (BACKUP_ON_RESTART=true), and start
  status                                   Show whether the server screen session is running
  stats                                    Show status and Java process resource usage
  console                                  Attach to the live server screen console (Ctrl+A, D to detach)
  cmd <command...>                         Send a console command to the running server
  logs [lines]                             Print the last N lines of logs/latest.log (default: 100)
  backup                                   Create a timestamped .tar.gz backup and prune old archives
  backups                                  List existing backup archives (newest first)
  restore <backup.tar.gz>                  Restore a backup archive (server must be stopped)
  fabric-install [mc] [loader] [installer] Download and install a Fabric server launcher JAR
  update-jar                               Update Fabric JAR (or JAR_DOWNLOAD_URL if set), keeping .bak
  mods <list|add|enable|disable|remove>    Manage Fabric mods in \${MC_DIR}/mods
  ui                                       Launch the local web dashboard (UI_HOST:UI_PORT)
  install-service                          Install and enable a systemd unit for this manager
  help                                     Show this help message

Configuration:
  Set variables in the environment or in .env (or pass CONFIG_FILE=/path/to/file).
  Key variables: MC_DIR, BACKUP_DIR, SERVER_JAR, MIN_RAM, MAX_RAM, EXTRA_JVM_FLAGS,
                 MC_VERSION, FABRIC_LOADER_VERSION, FABRIC_INSTALLER_VERSION, FABRIC_META_URL,
                 SCREEN_NAME, KEEP_BACKUPS, STOP_TIMEOUT, START_WAIT, BACKUP_ON_RESTART,
                 WEBHOOK_URL, JAR_DOWNLOAD_URL, JAR_SHA256, SYSTEMD_SERVICE_NAME, RUN_AS_USER,
                 UI_HOST, UI_PORT, UI_TOKEN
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
    fabric-install) shift; fabric_install "${1:-${MC_VERSION}}" "${2:-${FABRIC_LOADER_VERSION}}" "${3:-${FABRIC_INSTALLER_VERSION}}" ;;
    update-jar) update_jar ;;
    mods) shift; mods_cmd "$@" ;;
    ui) launch_ui ;;
    install-service) install_service ;;
    help|-h|--help) print_help ;;
    *)
        print_help >&2
        exit 1
        ;;
esac
