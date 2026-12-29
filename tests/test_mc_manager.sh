#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="${REPO_ROOT}/scripts/mc-manager.sh"

TMP_ROOT="$(mktemp -d)"
trap 'rm -rf -- "${TMP_ROOT}"' EXIT

FAKE_BIN="${TMP_ROOT}/bin"
mkdir -p "${FAKE_BIN}"

PASS=0
FAIL=0

pass() {
    PASS=$((PASS + 1))
    echo "PASS: $1"
}

fail() {
    FAIL=$((FAIL + 1))
    echo "FAIL: $1" >&2
}

assert_eq() {
    local actual="$1" expected="$2" label="$3"
    if [[ "${actual}" == "${expected}" ]]; then
        pass "${label}"
    else
        fail "${label} (expected '${expected}', got '${actual}')"
    fi
}

assert_contains() {
    local haystack="$1" needle="$2" label="$3"
    if [[ "${haystack}" == *"${needle}"* ]]; then
        pass "${label}"
    else
        fail "${label} (expected to contain '${needle}', got '${haystack}')"
    fi
}

reset_state() {
    rm -rf -- "${TMP_ROOT}/server" "${TMP_ROOT}/backups" "${TMP_ROOT}/state"
    mkdir -p "${TMP_ROOT}/server/logs" "${TMP_ROOT}/backups" "${TMP_ROOT}/state"
    : > "${TMP_ROOT}/state/screen_calls"
    : > "${TMP_ROOT}/state/curl_payload"
    : > "${TMP_ROOT}/state/ps_args"
    touch "${TMP_ROOT}/server/fabric-server-launch.jar"
}

# --- Mock binaries ---
cat > "${FAKE_BIN}/screen" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
STATE="${MOCK_STATE_DIR}"
echo "$*" >> "${STATE}/screen_calls"
if [[ "${1:-}" == "-list" ]]; then
    if [[ -f "${STATE}/screen_list" ]]; then
        cat "${STATE}/screen_list"
        exit 0
    fi
    echo "No Sockets found."
    exit 1
fi
if [[ "${1:-}" == "-dmS" ]]; then
    if [[ "${MOCK_START_FAIL:-0}" == "1" ]]; then
        exit 0
    fi
    printf '\t9999.%s\t(Detached)\n' "${2}" > "${STATE}/screen_list"
    exit 0
fi
if [[ "${1:-}" == "-S" ]]; then
    if [[ -n "${MOCK_SCREEN_FAIL_COMMAND:-}" && "$*" == *"${MOCK_SCREEN_FAIL_COMMAND}"* ]]; then
        exit 1
    fi
    if [[ "${MOCK_STOP_SUCCEEDS:-1}" == "1" && "$*" == *"stop"* ]]; then
        rm -f "${STATE}/screen_list"
    fi
    exit 0
fi
exit 0
EOF

cat > "${FAKE_BIN}/java" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF

cat > "${FAKE_BIN}/pgrep" <<'EOF'
#!/usr/bin/env bash
if [[ -f "${MOCK_STATE_DIR}/pgrep_out" ]]; then
    cat "${MOCK_STATE_DIR}/pgrep_out"
    exit 0
fi
exit 1
EOF

cat > "${FAKE_BIN}/ps" <<'EOF'
#!/usr/bin/env bash
echo "$*" > "${MOCK_STATE_DIR}/ps_args"
echo "  PID  PPID %CPU %MEM   RSS     ELAPSED CMD"
echo "  101     1  1.0  2.0 10000       00:10 java -jar server.jar nogui"
EOF

cat > "${FAKE_BIN}/curl" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
out=""
data=""
url=""
while [[ "$#" -gt 0 ]]; do
    case "$1" in
        -d) data="$2"; shift 2 ;;
        -o) out="$2"; shift 2 ;;
        http://*|https://*) url="$1"; shift ;;
        *) shift ;;
    esac
done
if [[ -n "${data}" ]]; then
    printf '%s' "${data}" > "${MOCK_STATE_DIR}/curl_payload"
fi
if [[ -n "${out}" ]]; then
    printf '%s\n' "${url}" >> "${MOCK_STATE_DIR}/curl_urls"
    if [[ "${MOCK_CURL_FAIL:-0}" == "1" ]]; then
        printf 'partial' > "${out}"
        exit 22
    fi
    if [[ -n "${MOCK_CURL_FILE:-}" ]]; then
        cp "${MOCK_CURL_FILE}" "${out}"
    else
        printf 'dummy-jar-contents' > "${out}"
    fi
elif [[ -z "${data}" && -n "${url}" ]]; then
    case "${url}" in
        */v2/versions/game)
            printf '[{"version":"1.21.4-rc1","stable":false},{"version":"1.21.3","stable":true}]\n'
            ;;
        */v2/versions/loader)
            printf '[{"version":"0.16.10","stable":true}]\n'
            ;;
        */v2/versions/installer)
            printf '[{"version":"1.0.1","stable":true}]\n'
            ;;
        *)
            exit 22
            ;;
    esac
fi
exit 0
EOF

cat > "${FAKE_BIN}/unzip" <<'EOF'
#!/usr/bin/env bash
exit "${MOCK_UNZIP_EXIT:-0}"
EOF

chmod +x "${FAKE_BIN}"/*
export PATH="${FAKE_BIN}:${PATH}"
export MOCK_STATE_DIR="${TMP_ROOT}/state"

run_mc() {
    env \
        MC_DIR="${TMP_ROOT}/server" \
        BACKUP_DIR="${TMP_ROOT}/backups" \
        START_WAIT=0 \
        STOP_TIMEOUT=1 \
        "${SCRIPT}" "$@"
}

# 1. Executable bit and help
if [[ -x "${SCRIPT}" ]]; then
    pass "script is executable"
else
    fail "script is executable"
fi
help_out="$("${SCRIPT}" --help)"
assert_contains "${help_out}" "Commands:" "--help prints commands"

# 2. is_running / status matches <pid>.<name>, rejects prefix collision and dead sockets
reset_state
printf 'There is a screen on:\n\t12345.mc-server\t(Detached)\n1 Socket.\n' > "${MOCK_STATE_DIR}/screen_list"
status_out="$(SCREEN_NAME=mc-server run_mc status)"
assert_eq "${status_out}" "Status: RUNNING (12345.mc-server)" "status matches <pid>.<name>"

status_out="$(SCREEN_NAME=mc run_mc status)"
assert_eq "${status_out}" "Status: STOPPED" "status rejects prefix match"

printf '\t12345.mc.prod\t(Detached)\n' > "${MOCK_STATE_DIR}/screen_list"
status_out="$(SCREEN_NAME=mcXprod run_mc status)"
assert_eq "${status_out}" "Status: STOPPED" "status treats dots literally"
status_out="$(SCREEN_NAME=mc.prod run_mc status)"
assert_eq "${status_out}" "Status: RUNNING (12345.mc.prod)" "status matches name containing dot"

printf '\t12345.mc-server\t(Dead ???)\n' > "${MOCK_STATE_DIR}/screen_list"
status_out="$(SCREEN_NAME=mc-server run_mc status)"
assert_eq "${status_out}" "Status: STOPPED" "status ignores dead screen sockets"

printf '\t12345.mc-server\t(12/28/2026 01:40:00 PM)\t(Detached)\n' > "${MOCK_STATE_DIR}/screen_list"
status_out="$(SCREEN_NAME=mc-server run_mc status)"
assert_eq "${status_out}" "Status: RUNNING (12345.mc-server)" "status handles timestamped screen -list"

# 3. start quoting and crash detection
reset_state
spaced_dir="${TMP_ROOT}/dir with 'quotes'"
mkdir -p "${spaced_dir}"
touch "${spaced_dir}/my server.jar"
MC_DIR="${spaced_dir}" SERVER_JAR="my server.jar" START_WAIT=0 BACKUP_DIR="${TMP_ROOT}/backups" \
    "${SCRIPT}" start >/dev/null
assert_contains "$(cat "${MOCK_STATE_DIR}/screen_calls")" "dir with 'quotes'" "start preserves spaces and quotes"

reset_state
if MOCK_START_FAIL=1 run_mc start >/dev/null 2>&1; then
    fail "start returns non-zero when server fails to stay up"
else
    pass "start returns non-zero when server fails to stay up"
fi

# 4. stop timeout fails and restart aborts without backing up
reset_state
printf '\t12345.mc-server\t(Detached)\n' > "${MOCK_STATE_DIR}/screen_list"
if MOCK_STOP_SUCCEEDS=0 run_mc restart >/dev/null 2>&1; then
    fail "restart aborts when stop times out"
else
    pass "restart aborts when stop times out"
fi
backup_count="$(find "${TMP_ROOT}/backups" -name 'mc_backup_*.tar.gz' | wc -l)"
assert_eq "${backup_count}" "0" "restart does not back up after stop timeout"

# 5. stats handles comma-joined PIDs
reset_state
printf '101,202' > "${MOCK_STATE_DIR}/pgrep_out"
run_mc stats >/dev/null
assert_contains "$(cat "${MOCK_STATE_DIR}/ps_args")" "-p 101,202" "stats passes comma-separated PIDs to ps"

# 6. backup flushes running server, creates valid archive, and rotates old backups
reset_state
echo "world-data" > "${TMP_ROOT}/server/level.dat"
printf '\t12345.mc-server\t(Detached)\n' > "${MOCK_STATE_DIR}/screen_list"
touch -d "2020-01-01 00:00:00" "${TMP_ROOT}/backups/mc_backup_20200101_000000.tar.gz"
touch -d "2021-01-01 00:00:00" "${TMP_ROOT}/backups/mc_backup_20210101_000000.tar.gz"
touch -d "2022-01-01 00:00:00" "${TMP_ROOT}/backups/mc_backup_20220101_000000.tar.gz"
KEEP_BACKUPS=2 run_mc backup >/dev/null
calls="$(cat "${MOCK_STATE_DIR}/screen_calls")"
assert_contains "${calls}" "save-off" "backup sends save-off when running"
assert_contains "${calls}" "save-all flush" "backup sends save-all flush when running"
assert_contains "${calls}" "save-on" "backup sends save-on after tar"
backup_count="$(find "${TMP_ROOT}/backups" -name 'mc_backup_*.tar.gz' | wc -l)"
assert_eq "${backup_count}" "2" "backup rotates to KEEP_BACKUPS"

# A partial live-backup failure must not leave world saving disabled or publish
# an archive. Two backups in one second must not overwrite each other.
reset_state
printf '\t12345.mc-server\t(Detached)\n' > "${MOCK_STATE_DIR}/screen_list"
if MOCK_SCREEN_FAIL_COMMAND="save-all flush" run_mc backup >/dev/null 2>&1; then
    fail "backup fails when save-all flush cannot be sent"
else
    pass "backup fails when save-all flush cannot be sent"
fi
assert_contains "$(cat "${MOCK_STATE_DIR}/screen_calls")" "save-on" "failed flush still sends save-on"
assert_eq "$(find "${TMP_ROOT}/backups" -name '*.tar.gz' | wc -l)" "0" "failed flush leaves no archive or temporary file"

reset_state
run_mc backup >/dev/null
run_mc backup >/dev/null
assert_eq "$(find "${TMP_ROOT}/backups" -name 'mc_backup_*.tar.gz' | wc -l)" "2" "backups never overwrite a previous archive"

# A held directory lock makes a competing backup or restore fail immediately.
archive="$(run_mc backups | awk 'NR==1 {print $1}')"
(
    flock -x 9
    if run_mc backup >/dev/null 2>&1; then
        exit 1
    fi
    if run_mc restore "${archive}" >/dev/null 2>&1; then
        exit 1
    fi
) 9<"${TMP_ROOT}/backups" && pass "backup and restore reject a competing operation" || fail "backup and restore reject a competing operation"

if MC_DIR="${TMP_ROOT}/server" BACKUP_DIR="${TMP_ROOT}/server" "${SCRIPT}" backup >/dev/null 2>&1; then
    fail "backup refuses BACKUP_DIR equal to MC_DIR"
else
    pass "backup refuses BACKUP_DIR equal to MC_DIR"
fi

# 7. notify escapes JSON safely
reset_state
special_name='mc "quoted"\prod'
SCREEN_NAME="${special_name}" WEBHOOK_URL="https://example.invalid/hook" run_mc start >/dev/null
payload="$(cat "${MOCK_STATE_DIR}/curl_payload")"
if command -v python3 >/dev/null 2>&1; then
    if python3 -c 'import json, sys; json.loads(sys.stdin.read())' <<< "${payload}"; then
        pass "webhook payload is valid JSON with quotes and backslashes"
    else
        fail "webhook payload is valid JSON (got: ${payload})"
    fi
else
    assert_contains "${payload}" '\"quoted\"\\prod' "webhook payload escapes quotes and backslashes"
fi

# 8. update-jar URL validation, SHA-256 verification, temp cleanup, and restart
reset_state
if JAR_DOWNLOAD_URL="file:///etc/passwd" run_mc update-jar >/dev/null 2>&1; then
    fail "update-jar rejects non-http(s) URLs"
else
    pass "update-jar rejects non-http(s) URLs"
fi

reset_state
if MOCK_CURL_FAIL=1 JAR_DOWNLOAD_URL="https://example.invalid/server.jar" run_mc update-jar >/dev/null 2>&1; then
    fail "update-jar fails on curl error"
else
    pass "update-jar fails on curl error"
fi
leftover="$(find "${TMP_ROOT}/server" -name '.update-*' | wc -l)"
assert_eq "${leftover}" "0" "update-jar cleans up temp file on error"

reset_state
new_jar="${TMP_ROOT}/new-server.jar"
printf 'new-jar-binary' > "${new_jar}"
good_sha="$(sha256sum "${new_jar}" | awk '{print $1}')"
if MOCK_CURL_FILE="${new_jar}" JAR_DOWNLOAD_URL="https://example.invalid/server.jar" JAR_SHA256="deadbeef" \
    run_mc update-jar >/dev/null 2>&1; then
    fail "update-jar rejects bad SHA-256"
else
    pass "update-jar rejects bad SHA-256"
fi

reset_state
printf '\t12345.mc-server\t(Detached)\n' > "${MOCK_STATE_DIR}/screen_list"
MOCK_CURL_FILE="${new_jar}" JAR_DOWNLOAD_URL="https://example.invalid/server.jar" JAR_SHA256="${good_sha}" \
    run_mc update-jar >/dev/null
assert_eq "$(cat "${TMP_ROOT}/server/fabric-server-launch.jar")" "new-jar-binary" "update-jar installs verified JAR"
if [[ -f "${TMP_ROOT}/server/fabric-server-launch.jar.bak" ]]; then
    pass "update-jar keeps .bak of previous JAR"
else
    fail "update-jar keeps .bak of previous JAR"
fi
assert_contains "$(cat "${MOCK_STATE_DIR}/screen_calls")" "-dmS mc-server" "update-jar restarts previously running server"

# 9. CONFIG_FILE does not override explicit env vars
reset_state
cat > "${TMP_ROOT}/mc.env" <<EOF
SCREEN_NAME="from-file"
STOP_TIMEOUT=7
EOF
printf '\t555.from-env\t(Detached)\n' > "${MOCK_STATE_DIR}/screen_list"
out="$(CONFIG_FILE="${TMP_ROOT}/mc.env" SCREEN_NAME=from-env run_mc status)"
assert_eq "${out}" "Status: RUNNING (555.from-env)" "explicit env var overrides CONFIG_FILE"

# 10. logs command
reset_state
printf 'line1\nline2\nline3\n' > "${TMP_ROOT}/server/logs/latest.log"
logs_out="$(run_mc logs 2)"
assert_eq "${logs_out}" $'line2\nline3' "logs prints requested tail lines"

# 11. fabric-install resolves latest stable versions and prepares mods/ + eula.txt
reset_state
rm -f "${TMP_ROOT}/server/fabric-server-launch.jar"
SERVER_JAR=fabric-server-launch.jar FABRIC_META_URL="https://meta.example.invalid" \
    run_mc fabric-install >/dev/null
assert_contains "$(cat "${MOCK_STATE_DIR}/curl_urls")" \
    "https://meta.example.invalid/v2/versions/loader/1.21.3/0.16.10/1.0.1/server/jar" \
    "fabric-install resolves latest stable Fabric URL"
if [[ -f "${TMP_ROOT}/server/fabric-server-launch.jar" && -d "${TMP_ROOT}/server/mods" ]]; then
    pass "fabric-install installs JAR and creates mods/"
else
    fail "fabric-install installs JAR and creates mods/"
fi
assert_eq "$(cat "${TMP_ROOT}/server/eula.txt")" "eula=false" "fabric-install creates eula=false starter"

# 12. update-jar defaults to Fabric Meta API when JAR_DOWNLOAD_URL is empty
reset_state
: > "${MOCK_STATE_DIR}/curl_urls"
touch "${TMP_ROOT}/server/fabric-server-launch.jar"
SERVER_JAR=fabric-server-launch.jar FABRIC_META_URL="https://meta.example.invalid" \
    run_mc update-jar >/dev/null
assert_contains "$(cat "${MOCK_STATE_DIR}/curl_urls")" \
    "/v2/versions/loader/1.21.3/0.16.10/1.0.1/server/jar" \
    "update-jar defaults to Fabric Meta API"

# 13. mods add/list/disable/enable/remove and path traversal protection
reset_state
mod_src="${TMP_ROOT}/sodium.jar"
printf 'fake-mod' > "${mod_src}"
run_mc mods add "${mod_src}" >/dev/null
assert_contains "$(run_mc mods list)" "enabled" "mods list shows enabled mod"
if run_mc mods add "${mod_src}" >/dev/null 2>&1; then
    fail "mods add refuses to overwrite an existing mod"
else
    pass "mods add refuses to overwrite an existing mod"
fi
run_mc mods disable sodium.jar >/dev/null
assert_contains "$(run_mc mods list)" "sodium.jar.disabled" "mods disable renames to .disabled"
run_mc mods enable sodium.jar.disabled >/dev/null
assert_contains "$(run_mc mods list)" "sodium.jar" "mods enable renames back to .jar"
if run_mc mods remove "../server.jar" >/dev/null 2>&1; then
    fail "mods remove rejects path traversal"
else
    pass "mods remove rejects path traversal"
fi
run_mc mods remove sodium.jar >/dev/null
if [[ -f "${TMP_ROOT}/server/mods/sodium.jar" ]]; then
    fail "mods remove deletes mod"
else
    pass "mods remove deletes mod"
fi

# 14. backups list and restore safety
reset_state
echo "original" > "${TMP_ROOT}/server/world.txt"
run_mc backup >/dev/null
bname="$(run_mc backups | awk 'NR==1 {print $1}')"
assert_contains "${bname}" "mc_backup_" "backups lists archive"
echo "modified" > "${TMP_ROOT}/server/world.txt"
printf '\t12345.mc-server\t(Detached)\n' > "${MOCK_STATE_DIR}/screen_list"
if run_mc restore "${bname}" >/dev/null 2>&1; then
    fail "restore refuses while server is running"
else
    pass "restore refuses while server is running"
fi
rm -f "${MOCK_STATE_DIR}/screen_list"
if run_mc restore "../outside.tar.gz" >/dev/null 2>&1; then
    fail "restore rejects path traversal"
else
    pass "restore rejects path traversal"
fi
run_mc restore "${bname}" >/dev/null
assert_eq "$(cat "${TMP_ROOT}/server/world.txt")" "original" "restore extracts archive cleanly"

# Reject archives containing parent-directory traversal before extraction.
python3 - "${TMP_ROOT}/backups/mc_backup_unsafe.tar.gz" <<'PY'
import io
import sys
import tarfile

payload = b"should never be extracted"
with tarfile.open(sys.argv[1], "w:gz") as archive:
    item = tarfile.TarInfo("../escape.txt")
    item.size = len(payload)
    archive.addfile(item, io.BytesIO(payload))
PY
if run_mc restore "mc_backup_unsafe.tar.gz" >/dev/null 2>&1; then
    fail "restore rejects unsafe archive member paths"
else
    pass "restore rejects unsafe archive member paths"
fi
if [[ -e "${TMP_ROOT}/escape.txt" ]]; then
    fail "unsafe backup does not write outside the server directory"
else
    pass "unsafe backup does not write outside the server directory"
fi

# 15. cmd rejects control characters and newlines
reset_state
printf '\t12345.mc-server\t(Detached)\n' > "${MOCK_STATE_DIR}/screen_list"
if run_mc cmd $'say hi\nstop' >/dev/null 2>&1; then
    fail "cmd rejects newline injection"
else
    pass "cmd rejects newline injection"
fi
if run_mc cmd $'say hi\x03' >/dev/null 2>&1; then
    fail "cmd rejects control characters"
else
    pass "cmd rejects control characters"
fi

# 16. mods enable/disable refuse to overwrite existing target file
reset_state
mkdir -p "${TMP_ROOT}/server/mods"
printf 'enabled-v2' > "${TMP_ROOT}/server/mods/dup.jar"
printf 'disabled-v1' > "${TMP_ROOT}/server/mods/dup.jar.disabled"
if run_mc mods enable dup.jar.disabled >/dev/null 2>&1; then
    fail "mods enable refuses to overwrite existing enabled mod"
else
    pass "mods enable refuses to overwrite existing enabled mod"
fi
if run_mc mods disable dup.jar >/dev/null 2>&1; then
    fail "mods disable refuses to overwrite existing disabled mod"
else
    pass "mods disable refuses to overwrite existing disabled mod"
fi
assert_eq "$(cat "${TMP_ROOT}/server/mods/dup.jar")" "enabled-v2" "mods enable leaves existing enabled mod intact"
assert_eq "$(cat "${TMP_ROOT}/server/mods/dup.jar.disabled")" "disabled-v1" "mods disable leaves existing disabled mod intact"

# 17. backup excludes nested BACKUP_DIR inside MC_DIR
reset_state
nested_backups="${TMP_ROOT}/server/backups"
mkdir -p "${nested_backups}"
echo "old-archive" > "${nested_backups}/mc_backup_old.tar.gz"
touch -d "2020-01-01 00:00:00" "${nested_backups}/mc_backup_old.tar.gz"
MC_DIR="${TMP_ROOT}/server" BACKUP_DIR="${nested_backups}" "${SCRIPT}" backup >/dev/null
latest_nested="$(find "${nested_backups}" -maxdepth 1 -name 'mc_backup_*.tar.gz' ! -name 'mc_backup_old.tar.gz' | head -n 1)"
if [[ -z "${latest_nested}" ]] || tar -tzf "${latest_nested}" | grep -q 'backups/'; then
    fail "backup excludes nested BACKUP_DIR inside MC_DIR"
else
    pass "backup excludes nested BACKUP_DIR inside MC_DIR"
fi

# 18. loaders list includes all supported loaders and Pumpkin
loaders_out="$("${SCRIPT}" loaders)"
for loader in fabric quilt vanilla paper folia purpur forge neoforge pumpkin; do
    assert_contains "${loaders_out}" "${loader}" "loaders lists ${loader}"
done
if run_mc install unknown-loader >/dev/null 2>&1; then
    fail "install rejects unknown server type"
else
    pass "install rejects unknown server type"
fi

# 19. Pumpkin native binary starts without java and writes/reads server state
reset_state
printf 'SERVER_TYPE=pumpkin\nSERVER_ENTRY=pumpkin\n' > "${TMP_ROOT}/server/.mc-server-type"
printf '#!/usr/bin/env bash\nexit 0\n' > "${TMP_ROOT}/server/pumpkin"
chmod +x "${TMP_ROOT}/server/pumpkin"
run_mc start >/dev/null
assert_contains "$(cat "${MOCK_STATE_DIR}/screen_calls")" "./\$2" "start launches Pumpkin native binary"

# 20. Forge/NeoForge start uses unix_args.txt when present
reset_state
mkdir -p "${TMP_ROOT}/server/libraries/net/neoforged/neoforge/26.3.0.1"
touch "${TMP_ROOT}/server/libraries/net/neoforged/neoforge/26.3.0.1/unix_args.txt"
printf 'SERVER_TYPE=neoforge\nSERVER_ENTRY=libraries/net/neoforged/neoforge/26.3.0.1/unix_args.txt\n' > "${TMP_ROOT}/server/.mc-server-type"
run_mc start >/dev/null
assert_contains "$(cat "${MOCK_STATE_DIR}/screen_calls")" "@libraries/net/neoforged/neoforge/26.3.0.1/unix_args.txt" "start launches NeoForge via unix_args.txt"

# 21. switch between installed loaders without deleting existing ones
reset_state
mkdir -p "${TMP_ROOT}/server/.loaders"
printf 'paper-jar' > "${TMP_ROOT}/server/paper-server.jar"
printf 'SERVER_TYPE=paper\nSERVER_ENTRY=paper-server.jar\nLOADER_VERSION=26.3\n' > "${TMP_ROOT}/server/.loaders/paper"
printf 'SERVER_TYPE=fabric\nSERVER_ENTRY=fabric-server-launch.jar\nLOADER_VERSION=26.4\n' > "${TMP_ROOT}/server/.loaders/fabric"
run_mc switch paper >/dev/null
assert_contains "$(cat "${TMP_ROOT}/server/.mc-server-type")" "SERVER_TYPE=paper" "switch activates paper"
assert_contains "$(run_mc loaders installed)" "* paper" "loaders installed marks active loader"
run_mc switch fabric >/dev/null
assert_contains "$(cat "${TMP_ROOT}/server/.mc-server-type")" "SERVER_TYPE=fabric" "switch activates fabric"
if [[ -f "${TMP_ROOT}/server/paper-server.jar" && -f "${TMP_ROOT}/server/fabric-server-launch.jar" ]]; then
    pass "switching loaders preserves both loader files"
else
    fail "switching loaders preserves both loader files"
fi
printf '\t12345.mc-server\t(Detached)\n' > "${MOCK_STATE_DIR}/screen_list"
if run_mc switch paper >/dev/null 2>&1; then
    fail "switch refuses while server is running"
else
    pass "switch refuses while server is running"
fi

# 22. world list, create, and use
reset_state
run_mc world create survival_s2 123456 >/dev/null
assert_contains "$(cat "${TMP_ROOT}/server/server.properties")" "level-name=survival_s2" "world create sets level-name"
assert_contains "$(cat "${TMP_ROOT}/server/server.properties")" "level-seed=123456" "world create sets level-seed"
mkdir -p "${TMP_ROOT}/server/creative_hub"
touch "${TMP_ROOT}/server/creative_hub/level.dat"
run_mc world use creative_hub >/dev/null
assert_contains "$(cat "${TMP_ROOT}/server/server.properties")" "level-name=creative_hub" "world use switches level-name"
assert_contains "$(run_mc world list)" "* creative_hub" "world list marks active world"
if run_mc world use "../escape" >/dev/null 2>&1; then
    fail "world use rejects path traversal"
else
    pass "world use rejects path traversal"
fi

echo ""
echo "Summary: ${PASS} passed, ${FAIL} failed"
[[ "${FAIL}" -eq 0 ]]
