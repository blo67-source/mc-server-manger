#!/usr/bin/env python3
"""Zero-dependency local web dashboard for the Fabric Minecraft Server Manager."""

from __future__ import annotations

import datetime as dt
import hmac
import ipaddress
import http.server
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

MAX_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MiB
MAX_JSON_BYTES = 256 * 1024  # 256 KiB

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
MANAGER_SCRIPT = Path(
    os.environ.get("MC_MANAGER_SCRIPT", str(SCRIPT_DIR / "mc-manager.sh"))
).resolve()
MC_DIR = Path(os.environ.get("MC_DIR", "/opt/minecraft/server"))
BACKUP_DIR = Path(os.environ.get("BACKUP_DIR", "/opt/minecraft/backups"))
SERVER_TYPE = os.environ.get("SERVER_TYPE", "fabric")
SERVER_JAR = os.environ.get("SERVER_JAR", "fabric-server-launch.jar")
PUMPKIN_BINARY = os.environ.get("PUMPKIN_BINARY", "pumpkin")
MIN_RAM = os.environ.get("MIN_RAM", "2G")
MAX_RAM = os.environ.get("MAX_RAM", "4G")
SCREEN_NAME = os.environ.get("SCREEN_NAME", "mc-server")
MC_VERSION = os.environ.get("MC_VERSION", "latest")
FABRIC_LOADER_VERSION = os.environ.get("FABRIC_LOADER_VERSION", "latest")
FABRIC_INSTALLER_VERSION = os.environ.get("FABRIC_INSTALLER_VERSION", "latest")
FABRIC_META_URL = os.environ.get("FABRIC_META_URL", "https://meta.fabricmc.net").rstrip("/")
UI_HOST = os.environ.get("UI_HOST", "127.0.0.1")
UI_PORT = int(os.environ.get("UI_PORT", "8080"))
UI_TOKEN = os.environ.get("UI_TOKEN", "")

SUPPORTED_LOADERS: list[dict[str, str]] = [
    {"id": "fabric", "name": "Fabric", "kind": "mods", "runtime": "Java"},
    {"id": "quilt", "name": "Quilt", "kind": "mods", "runtime": "Java"},
    {"id": "paper", "name": "Paper", "kind": "plugins", "runtime": "Java"},
    {"id": "folia", "name": "Folia", "kind": "plugins", "runtime": "Java"},
    {"id": "purpur", "name": "Purpur", "kind": "plugins", "runtime": "Java"},
    {"id": "vanilla", "name": "Vanilla (Mojang)", "kind": "vanilla", "runtime": "Java"},
    {"id": "forge", "name": "Forge", "kind": "mods", "runtime": "Java"},
    {"id": "neoforge", "name": "NeoForge", "kind": "mods", "runtime": "Java"},
    {"id": "pumpkin", "name": "Pumpkin (Rust)", "kind": "plugins", "runtime": "Native (no Java)"},
]
SUPPORTED_LOADER_IDS = {item["id"] for item in SUPPORTED_LOADERS}

ALLOWED_CLI_COMMANDS = {
    "start",
    "stop",
    "restart",
    "status",
    "stats",
    "cmd",
    "logs",
    "backup",
    "backups",
    "restore",
    "loaders",
    "install",
    "switch",
    "fabric-install",
    "update-jar",
    "world",
    "worlds",
    "mods",
    "help",
}

SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._+-][A-Za-z0-9._+ -]*$")
SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9._+-]+$")
CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
RAM_RE = re.compile(r"^[1-9][0-9]*[GMK]$")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def read_active_server_state() -> tuple[str, str]:
    stype = SERVER_TYPE
    sentry = PUMPKIN_BINARY if stype == "pumpkin" else SERVER_JAR
    state_file = MC_DIR / ".mc-server-type"
    if state_file.is_file():
        for raw_line in state_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" not in raw_line:
                continue
            k, v = raw_line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if k == "SERVER_TYPE" and v:
                stype = v
            elif k == "SERVER_ENTRY" and v:
                sentry = v
    return stype, sentry


def is_safe_filename(name: str) -> bool:
    return bool(
        name
        and name not in (".", "..")
        and "/" not in name
        and "\\" not in name
        and "\x00" not in name
        and not name.startswith("-")
        and SAFE_NAME_RE.match(name)
    )


def format_size(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{num_bytes} B"


def run_manager(args: list[str], timeout: int = 120) -> tuple[int, str, str]:
    sub_env = os.environ.copy()
    sub_env.pop("UI_TOKEN", None)
    try:
        with subprocess.Popen(
            [str(MANAGER_SCRIPT), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            env=sub_env,
            start_new_session=True,
        ) as proc:
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
                return proc.returncode, stdout, stderr
            except subprocess.TimeoutExpired:
                # Give the shell and children time to run cleanup traps before
                # forcefully terminating them (important during live backups).
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    stdout, stderr = proc.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    stdout, stderr = proc.communicate()
                return 124, stdout, f"{stderr}\nManager command timed out after {timeout}s."
    except OSError as exc:
        return 1, "", f"Could not run manager: {exc}"


def parse_stats_output(stdout: str) -> dict[str, Any]:
    lines = [line.rstrip() for line in stdout.splitlines() if line.strip()]
    running = False
    session = ""
    process: dict[str, str] | None = None

    if lines:
        first = lines[0]
        if first.startswith("Status: RUNNING"):
            running = True
            match = re.search(r"\(([^)]+)\)", first)
            session = match.group(1) if match else SCREEN_NAME

    if len(lines) >= 3 and "PID" in lines[1]:
        parts = lines[2].split(None, 6)
        if len(parts) >= 6:
            process = {
                "pid": parts[0],
                "ppid": parts[1],
                "cpu": parts[2],
                "mem": parts[3],
                "rss": parts[4],
                "elapsed": parts[5],
                "cmd": parts[6] if len(parts) >= 7 else "",
            }

    return {"running": running, "session": session, "process": process, "raw": stdout.strip()}


def list_mods() -> list[dict[str, Any]]:
    mods_dir = MC_DIR / "mods"
    if not mods_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for entry in sorted(mods_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file():
            continue
        if not (entry.name.endswith(".jar") or entry.name.endswith(".jar.disabled")):
            continue
        st = entry.stat()
        enabled = entry.name.endswith(".jar")
        items.append(
            {
                "name": entry.name,
                "enabled": enabled,
                "sizeBytes": st.st_size,
                "size": format_size(st.st_size),
                "modified": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
            }
        )
    return items


def list_backups() -> list[dict[str, Any]]:
    if not BACKUP_DIR.is_dir():
        return []
    result: list[dict[str, Any]] = []
    for entry in BACKUP_DIR.iterdir():
        if not entry.name.startswith("mc_backup_") or not entry.name.endswith(".tar.gz"):
            continue
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
            st = entry.stat()
        except FileNotFoundError:
            # Retention pruning can remove archives during status polling.
            continue
        result.append(
            {
                "name": entry.name,
                "sizeBytes": st.st_size,
                "size": format_size(st.st_size),
                "modified": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "_mtime": st.st_mtime,
            }
        )
    result.sort(key=lambda item: item["_mtime"], reverse=True)
    for item in result:
        del item["_mtime"]
    return result


def fetch_fabric_versions() -> dict[str, Any]:
    def get_list(endpoint: str, limit: int = 25) -> list[dict[str, Any]]:
        req = urllib.request.Request(
            f"{FABRIC_META_URL}{endpoint}",
            headers={"User-Agent": "mc-manager-ui/1.0"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        stable = [item for item in data if item.get("stable")]
        chosen = stable[:limit] if stable else data[:limit]
        return [{"version": item["version"], "stable": bool(item.get("stable"))} for item in chosen]

    return {
        "game": get_list("/v2/versions/game", 30),
        "loader": get_list("/v2/versions/loader", 20),
        "installer": get_list("/v2/versions/installer", 15),
    }


def validate_zip_file(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            return zf.testzip() is None
    except (zipfile.BadZipFile, OSError):
        return False


def get_eula_status() -> str:
    eula = MC_DIR / "eula.txt"
    if not eula.is_file():
        return "missing"
    text = eula.read_text(encoding="utf-8", errors="ignore").lower()
    if re.search(r"^\s*eula\s*=\s*true\b", text, re.MULTILINE):
        return "accepted"
    if re.search(r"^\s*eula\s*=\s*false\b", text, re.MULTILINE):
        return "declined"
    return "unknown"


def list_installed_loaders() -> list[dict[str, Any]]:
    active_type, _ = read_active_server_state()
    loaders_dir = MC_DIR / ".loaders"
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    if loaders_dir.is_dir():
        for entry in sorted(loaders_dir.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_file():
                continue
            meta: dict[str, str] = {}
            for raw_line in entry.read_text(encoding="utf-8", errors="ignore").splitlines():
                if "=" in raw_line:
                    k, v = raw_line.split("=", 1)
                    meta[k.strip()] = v.strip()
            ltype = meta.get("SERVER_TYPE", entry.name)
            lentry = meta.get("SERVER_ENTRY", "")
            if not ltype or not lentry:
                continue
            if not (MC_DIR / lentry).exists():
                continue
            seen.add(ltype)
            items.append(
                {
                    "type": ltype,
                    "entry": lentry,
                    "version": meta.get("LOADER_VERSION", "installed"),
                    "installedAt": meta.get("INSTALLED_AT", ""),
                    "active": ltype == active_type,
                }
            )
    # Auto-detect common loaders on disk even if installed before .loaders/ existed
    fallback_candidates = [
        ("fabric", SERVER_JAR),
        ("quilt", "quilt-server-launch.jar"),
        ("paper", "paper-server.jar"),
        ("folia", "folia-server.jar"),
        ("purpur", "purpur-server.jar"),
        ("vanilla", "vanilla-server.jar"),
        ("pumpkin", PUMPKIN_BINARY),
    ]
    for ltype, lentry in fallback_candidates:
        if ltype in seen:
            continue
        p = MC_DIR / lentry
        if p.is_file():
            items.append(
                {
                    "type": ltype,
                    "entry": lentry,
                    "version": "detected",
                    "installedAt": "",
                    "active": ltype == active_type,
                }
            )
    return items


def get_active_world() -> str:
    props = MC_DIR / "server.properties"
    if props.is_file():
        for raw_line in props.read_text(encoding="utf-8", errors="ignore").splitlines():
            if raw_line.lstrip().startswith("#") or "=" not in raw_line:
                continue
            k, v = raw_line.split("=", 1)
            if k.strip() == "level-name" and v.strip():
                return v.strip()
    return "world"


def _dir_size_bytes(path: Path) -> int:
    total = 0
    try:
        for root, _, files in os.walk(path):
            for fname in files:
                try:
                    total += (Path(root) / fname).stat().st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


def list_worlds(*, include_sizes: bool = True) -> list[dict[str, Any]]:
    if not MC_DIR.is_dir():
        return []
    active = get_active_world()
    skip_dirs = {"logs", "mods", "plugins", "config", "libraries", "versions", "crash-reports", "cache"}
    worlds: list[dict[str, Any]] = []
    for entry in sorted(MC_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name.startswith(".") or entry.name in skip_dirs:
            continue
        has_level_dat = (entry / "level.dat").is_file()
        if not has_level_dat and entry.name != active:
            continue
        if not include_sizes:
            worlds.append({"name": entry.name})
            continue
        size_bytes = _dir_size_bytes(entry)
        st = entry.stat()
        worlds.append(
            {
                "name": entry.name,
                "active": entry.name == active,
                "hasLevelDat": has_level_dat,
                "sizeBytes": size_bytes,
                "size": format_size(size_bytes),
                "modified": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
            }
        )
    return worlds


EDITABLE_ENV_KEYS = (
    "MIN_RAM",
    "MAX_RAM",
    "EXTRA_JVM_FLAGS",
    "MC_VERSION",
    "FABRIC_LOADER_VERSION",
    "FABRIC_INSTALLER_VERSION",
    "SCREEN_NAME",
    "KEEP_BACKUPS",
    "STOP_TIMEOUT",
    "START_WAIT",
    "BACKUP_ON_RESTART",
    "WEBHOOK_URL",
    "JAR_DOWNLOAD_URL",
    "JAR_SHA256",
)

EDITABLE_PROPS_KEYS = (
    "motd",
    "max-players",
    "difficulty",
    "gamemode",
    "pvp",
    "online-mode",
    "view-distance",
    "simulation-distance",
    "white-list",
    "server-port",
)


def get_config_file_path() -> Path:
    cfg = os.environ.get("MC_CONFIG_FILE", "").strip() or os.environ.get("CONFIG_FILE", "").strip()
    return Path(cfg) if cfg else (REPO_ROOT / ".env")


def ram_to_mb(value: str) -> float | None:
    val = value.strip().upper()
    if not RAM_RE.match(val):
        return None
    amount = int(val[:-1])
    unit = val[-1]
    if unit == "G":
        return float(amount * 1024)
    if unit == "M":
        return float(amount)
    if unit == "K":
        return float(amount) / 1024.0
    return None


def get_disk_usage(path: Path) -> dict[str, int] | None:
    """Return filesystem usage for the nearest existing parent of a directory."""
    try:
        target = path.resolve()
        while not target.exists() and target != target.parent:
            target = target.parent
        usage = shutil.disk_usage(target)
        return {"totalBytes": usage.total, "freeBytes": usage.free, "usedBytes": usage.used}
    except (OSError, RuntimeError):
        return None


def get_system_memory() -> dict[str, int] | None:
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None
    values_kb: dict[str, int] = {}
    try:
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ":" not in line:
                continue
            key, rest = line.split(":", 1)
            parts = rest.strip().split()
            if parts and parts[0].isdigit():
                values_kb[key.strip()] = int(parts[0])
    except OSError:
        return None
    total_kb = values_kb.get("MemTotal")
    if not total_kb:
        return None
    avail_kb = values_kb.get("MemAvailable", values_kb.get("MemFree", 0))
    used_kb = max(0, total_kb - avail_kb)
    return {
        "totalMb": round(total_kb / 1024),
        "availableMb": round(avail_kb / 1024),
        "usedMb": round(used_kb / 1024),
    }


def set_eula_accepted(accepted: bool) -> None:
    MC_DIR.mkdir(parents=True, exist_ok=True)
    eula_path = MC_DIR / "eula.txt"
    value = "true" if accepted else "false"
    if eula_path.is_file():
        lines = eula_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        out: list[str] = []
        replaced = False
        for line in lines:
            if re.match(r"^\s*eula\s*=", line, re.IGNORECASE):
                if not replaced:
                    out.append(f"eula={value}")
                    replaced = True
            else:
                out.append(line)
        if not replaced:
            out.append(f"eula={value}")
        eula_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    else:
        eula_path.write_text(f"# Updated by Fabric MC Manager Web UI\neula={value}\n", encoding="utf-8")


def load_env_settings() -> dict[str, str]:
    defaults: dict[str, str] = {
        "MIN_RAM": MIN_RAM,
        "MAX_RAM": MAX_RAM,
        "EXTRA_JVM_FLAGS": os.environ.get("EXTRA_JVM_FLAGS", ""),
        "MC_VERSION": MC_VERSION,
        "FABRIC_LOADER_VERSION": FABRIC_LOADER_VERSION,
        "FABRIC_INSTALLER_VERSION": FABRIC_INSTALLER_VERSION,
        "SCREEN_NAME": SCREEN_NAME,
        "KEEP_BACKUPS": os.environ.get("KEEP_BACKUPS", "7"),
        "STOP_TIMEOUT": os.environ.get("STOP_TIMEOUT", "30"),
        "START_WAIT": os.environ.get("START_WAIT", "2"),
        "BACKUP_ON_RESTART": os.environ.get("BACKUP_ON_RESTART", "true"),
        "WEBHOOK_URL": os.environ.get("WEBHOOK_URL", ""),
        "JAR_DOWNLOAD_URL": os.environ.get("JAR_DOWNLOAD_URL", ""),
        "JAR_SHA256": os.environ.get("JAR_SHA256", ""),
    }
    cfg_path = get_config_file_path()
    if cfg_path.is_file():
        for raw_line in cfg_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
                v = v[1:-1]
            if k in defaults:
                defaults[k] = v
    return defaults


def validate_and_normalize_env(data: dict[str, Any]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for key in EDITABLE_ENV_KEYS:
        if key not in data:
            continue
        val = str(data[key]).strip()
        if CONTROL_CHARS_RE.search(val):
            raise ValueError(f"{key} must not contain control characters or newlines")
        if key in ("MIN_RAM", "MAX_RAM"):
            val = val.upper()
            if not RAM_RE.match(val):
                raise ValueError(f"{key} must be like 512M, 2G, or 8G (got '{val}')")
        elif key in ("KEEP_BACKUPS", "STOP_TIMEOUT", "START_WAIT"):
            if not val.isdigit():
                raise ValueError(f"{key} must be a non-negative integer")
        elif key == "BACKUP_ON_RESTART":
            low = val.lower()
            if low not in ("true", "false"):
                raise ValueError("BACKUP_ON_RESTART must be 'true' or 'false'")
            val = low
        elif key == "SCREEN_NAME":
            if not is_safe_filename(val):
                raise ValueError("Invalid SCREEN_NAME")
        elif key in ("MC_VERSION", "FABRIC_LOADER_VERSION", "FABRIC_INSTALLER_VERSION"):
            if not SAFE_VERSION_RE.match(val):
                raise ValueError(f"Invalid {key}")
        elif key in ("WEBHOOK_URL", "JAR_DOWNLOAD_URL"):
            if val and not (val.startswith("http://") or val.startswith("https://")):
                raise ValueError(f"{key} must start with http:// or https://")
        elif key == "JAR_SHA256":
            if val and not SHA256_RE.match(val):
                raise ValueError("JAR_SHA256 must be a 64-character hex digest")
        cleaned[key] = val
    if "MIN_RAM" in cleaned or "MAX_RAM" in cleaned:
        current = load_env_settings()
        eff_min = cleaned.get("MIN_RAM", current.get("MIN_RAM", MIN_RAM))
        eff_max = cleaned.get("MAX_RAM", current.get("MAX_RAM", MAX_RAM))
        min_mb = ram_to_mb(eff_min)
        max_mb = ram_to_mb(eff_max)
        if min_mb is not None and max_mb is not None and min_mb > max_mb:
            raise ValueError(f"MIN_RAM ({eff_min}) cannot be greater than MAX_RAM ({eff_max})")
    return cleaned


def save_env_settings(updates: dict[str, str]) -> dict[str, str]:
    global MIN_RAM, MAX_RAM, SCREEN_NAME, MC_VERSION, FABRIC_LOADER_VERSION, FABRIC_INSTALLER_VERSION
    cfg_path = get_config_file_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    lines = cfg_path.read_text(encoding="utf-8", errors="ignore").splitlines() if cfg_path.is_file() else []
    remaining = dict(updates)
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            out.append(line)
            continue
        k, _ = line.split("=", 1)
        k_clean = k.strip()
        if k_clean in remaining:
            val = remaining.pop(k_clean)
            formatted = f'"{val}"' if (" " in val or "\t" in val) else val
            out.append(f"{k_clean}={formatted}")
        else:
            out.append(line)
    for k_clean, val in remaining.items():
        formatted = f'"{val}"' if (" " in val or "\t" in val) else val
        out.append(f"{k_clean}={formatted}")
    fd, tmp_name = tempfile.mkstemp(prefix=".env.tmp-", dir=cfg_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out) + "\n")
        os.replace(tmp_path, cfg_path)
    finally:
        tmp_path.unlink(missing_ok=True)

    for k_clean, val in updates.items():
        os.environ[k_clean] = val
    if "MIN_RAM" in updates:
        MIN_RAM = updates["MIN_RAM"]
    if "MAX_RAM" in updates:
        MAX_RAM = updates["MAX_RAM"]
    if "SCREEN_NAME" in updates:
        SCREEN_NAME = updates["SCREEN_NAME"]
    if "MC_VERSION" in updates:
        MC_VERSION = updates["MC_VERSION"]
    if "FABRIC_LOADER_VERSION" in updates:
        FABRIC_LOADER_VERSION = updates["FABRIC_LOADER_VERSION"]
    if "FABRIC_INSTALLER_VERSION" in updates:
        FABRIC_INSTALLER_VERSION = updates["FABRIC_INSTALLER_VERSION"]
    return load_env_settings()


def load_server_properties() -> dict[str, str]:
    defaults: dict[str, str] = {
        "motd": "A Minecraft Server",
        "max-players": "20",
        "difficulty": "easy",
        "gamemode": "survival",
        "pvp": "true",
        "online-mode": "true",
        "view-distance": "10",
        "simulation-distance": "10",
        "white-list": "false",
        "server-port": "25565",
    }
    props = MC_DIR / "server.properties"
    if props.is_file():
        for raw_line in props.read_text(encoding="utf-8", errors="ignore").splitlines():
            if raw_line.lstrip().startswith("#") or "=" not in raw_line:
                continue
            k, v = raw_line.split("=", 1)
            k = k.strip()
            if k in defaults:
                defaults[k] = v.strip()
    return defaults


def save_server_properties(data: dict[str, Any]) -> dict[str, str]:
    updates: dict[str, str] = {}
    for key in EDITABLE_PROPS_KEYS:
        if key not in data:
            continue
        val = str(data[key]).strip()
        if CONTROL_CHARS_RE.search(val):
            raise ValueError(f"{key} must not contain control characters or newlines")
        if key in ("max-players", "view-distance", "simulation-distance", "server-port"):
            if not val.isdigit():
                raise ValueError(f"{key} must be a non-negative integer")
        elif key in ("pvp", "online-mode", "white-list"):
            low = val.lower()
            if low not in ("true", "false"):
                raise ValueError(f"{key} must be 'true' or 'false'")
            val = low
        elif key == "difficulty":
            if val not in ("peaceful", "easy", "normal", "hard"):
                raise ValueError("difficulty must be peaceful, easy, normal, or hard")
        elif key == "gamemode":
            if val not in ("survival", "creative", "adventure", "spectator"):
                raise ValueError("gamemode must be survival, creative, adventure, or spectator")
        updates[key] = val

    MC_DIR.mkdir(parents=True, exist_ok=True)
    props = MC_DIR / "server.properties"
    lines = props.read_text(encoding="utf-8", errors="ignore").splitlines() if props.is_file() else []
    remaining = dict(updates)
    out: list[str] = []
    for line in lines:
        if line.lstrip().startswith("#") or "=" not in line:
            out.append(line)
            continue
        k, _ = line.split("=", 1)
        k_clean = k.strip()
        if k_clean in remaining:
            out.append(f"{k_clean}={remaining.pop(k_clean)}")
        else:
            out.append(line)
    for k_clean, val in remaining.items():
        out.append(f"{k_clean}={val}")
    props.write_text("\n".join(out) + "\n", encoding="utf-8")
    return load_server_properties()


def parse_cli_command(raw_command: str) -> list[str]:
    cmd = raw_command.strip()
    if not cmd or len(cmd) > 500:
        raise ValueError("Command must be 1-500 characters")
    if CONTROL_CHARS_RE.search(cmd):
        raise ValueError("Command must not contain control characters or newlines")
    try:
        tokens = shlex.split(cmd)
    except ValueError as exc:
        raise ValueError(f"Invalid command syntax: {exc}") from exc
    if tokens and tokens[0] in ("./scripts/mc-manager.sh", "scripts/mc-manager.sh", "mc-manager.sh"):
        tokens = tokens[1:]
    if not tokens:
        raise ValueError("Command is empty")
    sub = tokens[0].lower()
    if sub not in ALLOWED_CLI_COMMANDS:
        raise ValueError(
            f"Command '{sub}' is not allowed from the Web UI. Allowed: {', '.join(sorted(ALLOWED_CLI_COMMANDS))}"
        )
    return [sub, *tokens[1:]]


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fabric MC Manager</title>
<style>
  :root {
    --bg: #080c12;
    --surface: rgba(17, 24, 36, 0.88);
    --surface-solid: #111824;
    --surface-2: #182232;
    --border: rgba(148, 163, 184, 0.14);
    --border-strong: rgba(148, 163, 184, 0.26);
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #22c55e;
    --accent-2: #10b981;
    --accent-dim: rgba(34, 197, 94, 0.14);
    --danger: #ef4444;
    --danger-dim: rgba(239, 68, 68, 0.14);
    --warn: #f59e0b;
    --warn-dim: rgba(245, 158, 11, 0.14);
    --info: #38bdf8;
    --info-dim: rgba(56, 189, 248, 0.14);
    --radius: 14px;
    --shadow: 0 12px 32px rgba(0, 0, 0, 0.35);
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: "Inter", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background:
      radial-gradient(900px 420px at 12% -8%, rgba(34, 197, 94, 0.12), transparent 60%),
      radial-gradient(760px 380px at 90% -10%, rgba(56, 189, 248, 0.10), transparent 60%),
      var(--bg);
    color: var(--text);
    font-family: var(--sans);
    min-height: 100vh;
    line-height: 1.45;
  }
  ::-webkit-scrollbar { width: 8px; height: 8px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: rgba(148, 163, 184, 0.22); border-radius: 999px; }
  ::-webkit-scrollbar-thumb:hover { background: rgba(148, 163, 184, 0.36); }

  header {
    position: sticky;
    top: 0;
    z-index: 30;
    background: rgba(10, 15, 23, 0.82);
    backdrop-filter: blur(14px);
    -webkit-backdrop-filter: blur(14px);
    border-bottom: 1px solid var(--border);
    padding: 14px 24px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 13px;
  }
  .logo {
    width: 38px;
    height: 38px;
    border-radius: 10px;
    background: linear-gradient(135deg, #22c55e, #059669);
    display: grid;
    place-items: center;
    font-weight: 800;
    font-size: 16px;
    color: #032210;
    box-shadow: 0 4px 18px rgba(34, 197, 94, 0.32), inset 0 1px 0 rgba(255,255,255,0.35);
  }
  .brand h1 {
    margin: 0;
    font-size: 16px;
    font-weight: 700;
    letter-spacing: -0.01em;
  }
  .brand span {
    font-size: 12px;
    color: var(--muted);
  }
  .header-right {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .pill {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 5px 12px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--muted);
  }
  .pill.running {
    color: #4ade80;
    background: var(--accent-dim);
    border-color: rgba(34, 197, 94, 0.38);
  }
  .pill.stopped {
    color: #fca5a5;
    background: var(--danger-dim);
    border-color: rgba(239, 68, 68, 0.35);
  }
  .pill.warn {
    color: #fcd34d;
    background: var(--warn-dim);
    border-color: rgba(245, 158, 11, 0.35);
  }
  .pill.info {
    color: #7dd3fc;
    background: var(--info-dim);
    border-color: rgba(56, 189, 248, 0.35);
  }
  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: currentColor;
  }
  .pill.running .dot {
    box-shadow: 0 0 0 0 rgba(74, 222, 128, 0.6);
    animation: pulse 2s infinite;
  }
  @keyframes pulse {
    0% { box-shadow: 0 0 0 0 rgba(74, 222, 128, 0.55); }
    70% { box-shadow: 0 0 0 7px rgba(74, 222, 128, 0); }
    100% { box-shadow: 0 0 0 0 rgba(74, 222, 128, 0); }
  }
  button, .btn {
    font-family: inherit;
    font-size: 13px;
    font-weight: 600;
    padding: 8px 14px;
    border-radius: 9px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--text);
    cursor: pointer;
    transition: transform 0.12s ease, background 0.15s ease, border-color 0.15s ease, opacity 0.15s ease;
  }
  button:hover:not(:disabled) { border-color: var(--border-strong); background: #202d42; }
  button:active:not(:disabled) { transform: translateY(1px); }
  button:disabled { opacity: 0.45; cursor: not-allowed; }
  button.primary {
    background: linear-gradient(135deg, #22c55e, #16a34a);
    border-color: rgba(34, 197, 94, 0.6);
    color: #032210;
    box-shadow: 0 4px 14px rgba(34, 197, 94, 0.22);
  }
  button.primary:hover:not(:disabled) {
    background: linear-gradient(135deg, #4ade80, #22c55e);
    border-color: #4ade80;
  }
  button.danger {
    background: var(--danger-dim);
    border-color: rgba(239, 68, 68, 0.38);
    color: #fca5a5;
  }
  button.danger:hover:not(:disabled) { background: rgba(239, 68, 68, 0.24); }
  button.small { padding: 5px 11px; font-size: 12px; border-radius: 7px; }

  main {
    max-width: 1220px;
    margin: 0 auto;
    padding: 22px 24px 56px;
  }
  .tabs {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 6px;
    padding: 5px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    margin-bottom: 20px;
  }
  .tab {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 8px 15px;
    color: var(--muted);
    font-size: 13.5px;
    font-weight: 600;
  }
  .tab:hover { color: var(--text); background: rgba(255, 255, 255, 0.04); border-color: transparent; }
  .tab.active {
    color: #86efac;
    background: var(--accent-dim);
    border-color: rgba(34, 197, 94, 0.32);
  }
  .panel { display: none; animation: fadeIn 0.16s ease; }
  .panel.active { display: block; }
  @keyframes fadeIn { from { opacity: 0; transform: translateY(3px); } to { opacity: 1; transform: translateY(0); } }

  .stats-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 12px;
    margin-bottom: 18px;
  }
  .stat-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 14px 16px;
    box-shadow: var(--shadow);
    position: relative;
    overflow: hidden;
  }
  .stat-card::before {
    content: "";
    position: absolute;
    inset: 0 0 auto 0;
    height: 2px;
    background: linear-gradient(90deg, rgba(34, 197, 94, 0.55), rgba(56, 189, 248, 0.45));
    opacity: 0.7;
  }
  .stat-card .label {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--muted);
    margin-bottom: 6px;
  }
  .stat-card .value {
    font-size: 18px;
    font-weight: 700;
    font-family: var(--mono);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .stat-card progress { width: 100%; height: 6px; accent-color: #22c55e; margin-top: 8px; }
  .stat-card progress.low-space { accent-color: #f59e0b; }
  .disk-detail { color: var(--muted); font-size: 11px; margin-top: 4px; }
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 20px;
    margin-bottom: 18px;
    box-shadow: var(--shadow);
  }
  .card-header {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    margin-bottom: 14px;
  }
  .card-header h2 {
    margin: 0;
    font-size: 15px;
    font-weight: 700;
    letter-spacing: -0.01em;
  }
  .row {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }
  input[type="text"], input[type="url"], input[type="password"], select {
    background: rgba(8, 12, 18, 0.85);
    border: 1px solid var(--border);
    border-radius: 9px;
    color: var(--text);
    padding: 9px 12px;
    font-family: inherit;
    font-size: 13px;
    transition: border-color 0.15s, box-shadow 0.15s;
  }
  input:focus, select:focus {
    outline: none;
    border-color: var(--accent);
    box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.14);
  }
  pre.console {
    background: #05080d;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px;
    margin: 0;
    height: 410px;
    overflow: auto;
    font-family: var(--mono);
    font-size: 12.5px;
    line-height: 1.55;
    white-space: pre-wrap;
    word-break: break-word;
    color: #cbd5e1;
  }
  .cmd-bar {
    display: flex;
    gap: 8px;
    margin-top: 10px;
  }
  .cmd-bar input {
    flex: 1;
    font-family: var(--mono);
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }
  th, td {
    text-align: left;
    padding: 11px 12px;
    border-bottom: 1px solid var(--border);
  }
  th {
    color: var(--muted);
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
  }
  tbody tr:hover td { background: rgba(255, 255, 255, 0.02); }
  tr:last-child td { border-bottom: none; }
  .mono { font-family: var(--mono); }
  .muted { color: var(--muted); }
  .empty {
    text-align: center;
    padding: 28px;
    color: var(--muted);
    font-size: 13px;
  }
  .dropzone {
    border: 2px dashed var(--border-strong);
    border-radius: var(--radius);
    padding: 24px;
    text-align: center;
    color: var(--muted);
    cursor: pointer;
    transition: border-color 0.15s, background 0.15s;
    margin-bottom: 14px;
  }
  .dropzone.dragover {
    border-color: var(--accent);
    background: var(--accent-dim);
    color: var(--text);
  }
  .form-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 12px;
    margin-bottom: 14px;
  }
  .field label {
    display: block;
    font-size: 12px;
    color: var(--muted);
    margin-bottom: 5px;
    font-weight: 500;
  }
  .field select, .field input { width: 100%; }
  .kv-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
    gap: 10px;
  }
  .kv {
    background: rgba(8, 12, 18, 0.65);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 11px 13px;
  }
  .kv .k { font-size: 11px; color: var(--muted); margin-bottom: 3px; text-transform: uppercase; letter-spacing: 0.04em; }
  .kv .v { font-size: 12.5px; font-family: var(--mono); word-break: break-all; }
  pre.output {
    background: #05080d;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px;
    margin-top: 12px;
    font-family: var(--mono);
    font-size: 12px;
    white-space: pre-wrap;
    color: #93c5fd;
    display: none;
  }
  #toast {
    position: fixed;
    bottom: 22px;
    right: 22px;
    background: var(--surface-solid);
    border: 1px solid var(--border-strong);
    padding: 12px 16px;
    border-radius: 11px;
    font-size: 13px;
    max-width: 400px;
    box-shadow: 0 14px 36px rgba(0, 0, 0, 0.55);
    display: none;
    z-index: 50;
  }
  #toast.ok { border-color: rgba(34, 197, 94, 0.55); color: #86efac; }
  #toast.err { border-color: rgba(239, 68, 68, 0.55); color: #fca5a5; }
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.75);
    backdrop-filter: blur(6px);
    display: none;
    align-items: center;
    justify-content: center;
    z-index: 100;
  }
  .modal-backdrop.open { display: flex; }
  .modal {
    background: var(--surface-solid);
    border: 1px solid var(--border-strong);
    border-radius: var(--radius);
    padding: 24px;
    width: min(400px, 92vw);
    box-shadow: var(--shadow);
  }
  .modal h3 { margin: 0 0 8px; font-size: 16px; }
  .modal p { margin: 0 0 14px; font-size: 13px; color: var(--muted); }
  .modal input { width: 100%; margin-bottom: 12px; }
  .notice {
    background: var(--warn-dim);
    border: 1px solid rgba(245, 158, 11, 0.38);
    color: #fcd34d;
    border-radius: 10px;
    padding: 11px 15px;
    font-size: 13px;
    margin-bottom: 16px;
    display: none;
  }
  .mem-box {
    background: rgba(8, 12, 18, 0.72);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 14px;
    margin-bottom: 14px;
  }
  .mem-top {
    display: flex;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    font-size: 12px;
    color: var(--muted);
    margin-bottom: 8px;
  }
  .mem-bar {
    width: 100%;
    height: 10px;
    border-radius: 999px;
    background: rgba(148, 163, 184, 0.14);
    overflow: hidden;
  }
  .mem-bar-fill {
    height: 100%;
    background: linear-gradient(90deg, #22c55e, #38bdf8);
    border-radius: 999px;
    transition: width 0.25s ease;
  }
  .chip-row {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 14px;
  }
  .chip {
    font-size: 12px;
    font-weight: 600;
    font-family: var(--mono);
    padding: 5px 10px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: rgba(255, 255, 255, 0.04);
    color: #cbd5e1;
  }
  .chip:hover:not(:disabled) {
    border-color: rgba(34, 197, 94, 0.45);
    color: #86efac;
    background: var(--accent-dim);
  }
</style>
</head>
<body>
<header>
  <div class="brand">
    <div class="logo">MC</div>
    <div>
      <h1>Fabric MC Manager</h1>
      <span id="subtitle">Connecting...</span>
    </div>
  </div>
  <div class="header-right">
    <span id="status-pill" class="pill"><span class="dot"></span>Checking</span>
    <button id="btn-start" class="primary" onclick="serverAction('start')">Start</button>
    <button id="btn-restart" onclick="serverAction('restart', true)">Restart</button>
    <button id="btn-stop" class="danger" onclick="serverAction('stop', true)">Stop</button>
    <button id="btn-backup" onclick="createBackup()">Backup</button>
  </div>
</header>

<main>
  <div id="eula-notice" class="notice"></div>

  <div class="tabs">
    <button class="tab active" data-tab="overview">Console &amp; Stats</button>
    <button class="tab" data-tab="worlds">Worlds <span id="worlds-tab-count" class="muted"></span></button>
    <button class="tab" data-tab="mods">Mods <span id="mods-tab-count" class="muted"></span></button>
    <button class="tab" data-tab="backups">Backups <span id="backups-tab-count" class="muted"></span></button>
    <button class="tab" data-tab="fabric">Server Setup</button>
    <button class="tab" data-tab="settings">Settings &amp; RAM</button>
    <button class="tab" data-tab="cli">Manager CLI</button>
  </div>

  <!-- Overview / Console -->
  <section id="panel-overview" class="panel active">
    <div class="stats-grid">
      <div class="stat-card"><div class="label">Loader</div><div class="value" id="stat-loader">—</div></div>
      <div class="stat-card"><div class="label">World</div><div class="value" id="stat-world">—</div></div>
      <div class="stat-card"><div class="label">CPU</div><div class="value" id="stat-cpu">—</div></div>
      <div class="stat-card"><div class="label">Memory</div><div class="value" id="stat-mem">—</div></div>
      <div class="stat-card"><div class="label">RSS</div><div class="value" id="stat-rss">—</div></div>
      <div class="stat-card"><div class="label">Uptime</div><div class="value" id="stat-uptime">—</div></div>
      <div class="stat-card"><div class="label">Mods</div><div class="value" id="stat-mods">—</div></div>
      <div class="stat-card"><div class="label">Backups</div><div class="value" id="stat-backups">—</div></div>
      <div class="stat-card"><div class="label">Server disk free</div><div class="value" id="stat-server-disk">—</div><progress id="server-disk-meter" max="100" value="0" aria-label="Server filesystem used"></progress><div class="disk-detail" id="server-disk-detail"></div></div>
      <div class="stat-card"><div class="label">Backup disk free</div><div class="value" id="stat-backup-disk">—</div><progress id="backup-disk-meter" max="100" value="0" aria-label="Backup filesystem used"></progress><div class="disk-detail" id="backup-disk-detail"></div></div>
    </div>

    <div class="card">
      <div class="card-header">
        <h2>Server Console &amp; Logs</h2>
        <div class="row">
          <input type="text" id="log-filter" placeholder="Filter logs..." oninput="renderLogs()">
          <select id="log-lines" onchange="loadLogs()">
            <option value="50">50 lines</option>
            <option value="100" selected>100 lines</option>
            <option value="250">250 lines</option>
            <option value="500">500 lines</option>
          </select>
          <label class="row muted" style="font-size:12px;">
            <input type="checkbox" id="auto-refresh" checked> Auto
          </label>
          <button class="small" onclick="loadLogs()">Refresh</button>
        </div>
      </div>
      <pre id="console-output" class="console">Loading logs...</pre>
      <form class="cmd-bar" onsubmit="sendConsoleCmd(event)">
        <input type="text" id="cmd-input" placeholder="Send server command (e.g. list, say hello, save-all)..." autocomplete="off">
        <button type="submit" class="primary">Send</button>
      </form>
    </div>
  </section>

  <!-- Worlds -->
  <section id="panel-worlds" class="panel">
    <div class="card">
      <div class="card-header">
        <h2>Create or Switch World</h2>
        <span id="active-world-pill" class="pill info">Active: world</span>
      </div>
      <form class="form-grid" onsubmit="createWorld(event)">
        <div class="field">
          <label for="new-world-name">World Name</label>
          <input type="text" id="new-world-name" placeholder="e.g. survival_s2" required>
        </div>
        <div class="field">
          <label for="new-world-seed">Seed (optional)</label>
          <input type="text" id="new-world-seed" placeholder="Leave empty for random">
        </div>
        <div class="field" style="display:flex; align-items:flex-end;">
          <button type="submit" class="primary" style="width:100%">Create &amp; Activate World</button>
        </div>
      </form>
      <span class="muted" style="font-size:12px;">Stop the server before switching or creating a world. Updates <code>level-name</code> in <code>server.properties</code>.</span>
    </div>

    <div class="card">
      <div class="card-header">
        <h2>Available Worlds</h2>
        <button class="small" onclick="loadWorlds()">Refresh</button>
      </div>
      <table>
        <thead><tr><th>World Folder</th><th>Status</th><th>Size</th><th>Modified</th><th style="text-align:right">Actions</th></tr></thead>
        <tbody id="worlds-tbody"><tr><td colspan="5" class="empty">Loading...</td></tr></tbody>
      </table>
    </div>
  </section>

  <!-- Mods -->
  <section id="panel-mods" class="panel">
    <div class="card">
      <div class="card-header">
        <h2>Install Mod</h2>
      </div>
      <div id="mod-dropzone" class="dropzone" onclick="document.getElementById('mod-file').click()">
        Drop a <span class="mono">.jar</span> mod file here, or click to browse
        <input type="file" id="mod-file" accept=".jar" style="display:none" onchange="uploadModFiles(this.files)">
      </div>
      <form class="row" onsubmit="addModUrl(event)">
        <input type="url" id="mod-url" placeholder="https://example.com/mod.jar" style="flex:1; min-width:220px;" required>
        <button type="submit" class="primary">Add from URL</button>
      </form>
    </div>

    <div class="card">
      <div class="card-header">
        <h2>Installed Mods</h2>
        <button class="small" onclick="loadMods()">Refresh</button>
      </div>
      <table>
        <thead><tr><th>Mod File</th><th>Status</th><th>Size</th><th>Modified</th><th style="text-align:right">Actions</th></tr></thead>
        <tbody id="mods-tbody"><tr><td colspan="5" class="empty">Loading...</td></tr></tbody>
      </table>
    </div>
  </section>

  <!-- Backups -->
  <section id="panel-backups" class="panel">
    <div class="card">
      <div class="card-header">
        <h2>Backups</h2>
        <div class="row">
          <button class="small" onclick="loadBackups()">Refresh</button>
          <button class="primary small" onclick="createBackup()">Create Backup</button>
        </div>
      </div>
      <table>
        <thead><tr><th>Archive</th><th>Size</th><th>Created</th><th style="text-align:right">Actions</th></tr></thead>
        <tbody id="backups-tbody"><tr><td colspan="4" class="empty">Loading...</td></tr></tbody>
      </table>
    </div>
  </section>

  <!-- Server Setup -->
  <section id="panel-fabric" class="panel">
    <div class="card">
      <div class="card-header">
        <h2>Installed Loaders (Switch Anytime)</h2>
        <button class="small" onclick="loadInstalledLoaders()">Refresh</button>
      </div>
      <table>
        <thead><tr><th>Loader</th><th>Version</th><th>Entry Point</th><th>Status</th><th style="text-align:right">Actions</th></tr></thead>
        <tbody id="installed-loaders-tbody"><tr><td colspan="5" class="empty">Loading...</td></tr></tbody>
      </table>
    </div>

    <div class="card">
      <div class="card-header">
        <h2>Install / Update Server Loader</h2>
        <button class="small" onclick="loadFabricVersions()">Reload Fabric Versions</button>
      </div>
      <div class="form-grid">
        <div class="field">
          <label for="loader-type">Server Type / Loader</label>
          <select id="loader-type" onchange="onLoaderTypeChange()">
            <option value="fabric">Fabric (Mods • Java)</option>
            <option value="quilt">Quilt (Mods • Java)</option>
            <option value="paper">Paper (Plugins • Java)</option>
            <option value="folia">Folia (Multithreaded Plugins • Java)</option>
            <option value="purpur">Purpur (Plugins • Java)</option>
            <option value="vanilla">Vanilla (Mojang • Java)</option>
            <option value="forge">Forge (Mods • Java)</option>
            <option value="neoforge">NeoForge (Mods • Java)</option>
            <option value="pumpkin">Pumpkin (Rust • No Java Required)</option>
          </select>
        </div>
        <div class="field" id="field-generic-mc" style="display:none">
          <label for="generic-mc" id="label-generic-mc">Minecraft Version</label>
          <input type="text" id="generic-mc" value="latest" placeholder="latest or e.g. 1.21.4">
        </div>
        <div class="field" id="field-generic-loader" style="display:none">
          <label for="generic-loader">Loader / Build Version</label>
          <input type="text" id="generic-loader" value="latest" placeholder="latest">
        </div>
        <div class="field" id="field-fabric-mc">
          <label for="fabric-mc">Minecraft Version</label>
          <select id="fabric-mc"><option value="latest">latest</option></select>
        </div>
        <div class="field" id="field-fabric-loader">
          <label for="fabric-loader">Fabric Loader</label>
          <select id="fabric-loader"><option value="latest">latest</option></select>
        </div>
        <div class="field" id="field-fabric-installer">
          <label for="fabric-installer">Fabric Installer</label>
          <select id="fabric-installer"><option value="latest">latest</option></select>
        </div>
      </div>
      <div class="row">
        <button class="primary" onclick="installServer()">Install / Update Server</button>
        <span id="loader-hint" class="muted" style="font-size:12px;">Existing loaders are preserved so you can switch back anytime.</span>
      </div>
      <pre id="fabric-output" class="output"></pre>
    </div>

    <div class="card">
      <div class="card-header"><h2>Server Configuration</h2></div>
      <div id="config-grid" class="kv-grid"></div>
    </div>
  </section>

  <!-- Settings & RAM -->
  <section id="panel-settings" class="panel">
    <div class="card">
      <div class="card-header">
        <h2>RAM, JVM &amp; Manager Settings (.env)</h2>
        <div class="row">
          <span id="settings-cfg-pill" class="pill info">.env</span>
          <button type="button" class="small" onclick="loadSettings()">Reload</button>
        </div>
      </div>
      <div id="sys-mem-box" class="mem-box" style="display:none">
        <div class="mem-top">
          <span id="sys-mem-label">Host System RAM</span>
          <span id="sys-mem-values" class="mono"></span>
        </div>
        <div class="mem-bar"><div id="sys-mem-fill" class="mem-bar-fill" style="width:0%"></div></div>
      </div>
      <div class="chip-row">
        <span class="muted" style="font-size:12px; align-self:center; margin-right:4px;">RAM Presets:</span>
        <button type="button" class="chip" onclick="applyRamPreset('1G','2G')">1G / 2G</button>
        <button type="button" class="chip" onclick="applyRamPreset('2G','4G')">2G / 4G</button>
        <button type="button" class="chip" onclick="applyRamPreset('4G','6G')">4G / 6G</button>
        <button type="button" class="chip" onclick="applyRamPreset('4G','8G')">4G / 8G</button>
        <button type="button" class="chip" onclick="applyRamPreset('6G','12G')">6G / 12G</button>
        <button type="button" class="chip" onclick="applyRamPreset('8G','16G')">8G / 16G</button>
      </div>
      <form onsubmit="saveEnvSettings(event)">
        <div class="form-grid">
          <div class="field"><label for="cfg-MIN_RAM">Min RAM (-Xms)</label><input type="text" id="cfg-MIN_RAM" placeholder="2G" required></div>
          <div class="field"><label for="cfg-MAX_RAM">Max RAM (-Xmx)</label><input type="text" id="cfg-MAX_RAM" placeholder="4G" required></div>
          <div class="field"><label for="cfg-EXTRA_JVM_FLAGS">Extra JVM Flags</label><input type="text" id="cfg-EXTRA_JVM_FLAGS" placeholder="Optional flags"></div>
          <div class="field"><label for="cfg-SCREEN_NAME">Screen Session Name</label><input type="text" id="cfg-SCREEN_NAME" required></div>
          <div class="field"><label for="cfg-KEEP_BACKUPS">Keep Backups</label><input type="text" id="cfg-KEEP_BACKUPS" required></div>
          <div class="field">
            <label for="cfg-BACKUP_ON_RESTART">Backup on Restart</label>
            <select id="cfg-BACKUP_ON_RESTART"><option value="true">true</option><option value="false">false</option></select>
          </div>
          <div class="field"><label for="cfg-STOP_TIMEOUT">Stop Timeout (sec)</label><input type="text" id="cfg-STOP_TIMEOUT" required></div>
          <div class="field"><label for="cfg-START_WAIT">Start Wait (sec)</label><input type="text" id="cfg-START_WAIT" required></div>
          <div class="field"><label for="cfg-MC_VERSION">Default MC Version</label><input type="text" id="cfg-MC_VERSION" required></div>
          <div class="field"><label for="cfg-WEBHOOK_URL">Webhook URL</label><input type="url" id="cfg-WEBHOOK_URL" placeholder="https://..."></div>
          <div class="field"><label for="cfg-JAR_DOWNLOAD_URL">Custom JAR URL</label><input type="url" id="cfg-JAR_DOWNLOAD_URL" placeholder="Optional override"></div>
          <div class="field"><label for="cfg-JAR_SHA256">JAR SHA-256</label><input type="text" id="cfg-JAR_SHA256" placeholder="Optional 64-hex"></div>
        </div>
        <div class="row">
          <button type="submit" class="primary">Save Manager Settings</button>
          <button type="button" onclick="saveEnvSettings(event, true)">Save &amp; Restart Server</button>
          <button type="button" class="small" onclick="applyAikarsFlags()">Apply Aikar's Flags</button>
          <button type="button" class="small" onclick="document.getElementById('cfg-EXTRA_JVM_FLAGS').value=''">Clear Flags</button>
          <span class="muted" style="font-size:12px;">Changes apply immediately to new starts/restarts.</span>
        </div>
      </form>
    </div>

    <div class="card">
      <div class="card-header">
        <h2>Minecraft Server Properties (server.properties)</h2>
        <div class="row">
          <span id="props-eula-pill" class="pill warn">EULA: unknown</span>
          <button type="button" id="btn-accept-eula" class="small primary" onclick="acceptEula()">Accept EULA</button>
          <button type="button" class="small" onclick="loadSettings()">Reload</button>
        </div>
      </div>
      <form onsubmit="saveServerProps(event)">
        <div class="form-grid">
          <div class="field"><label for="prop-motd">MOTD</label><input type="text" id="prop-motd"></div>
          <div class="field"><label for="prop-max-players">Max Players</label><input type="text" id="prop-max-players"></div>
          <div class="field">
            <label for="prop-difficulty">Difficulty</label>
            <select id="prop-difficulty">
              <option value="peaceful">peaceful</option>
              <option value="easy">easy</option>
              <option value="normal">normal</option>
              <option value="hard">hard</option>
            </select>
          </div>
          <div class="field">
            <label for="prop-gamemode">Gamemode</label>
            <select id="prop-gamemode">
              <option value="survival">survival</option>
              <option value="creative">creative</option>
              <option value="adventure">adventure</option>
              <option value="spectator">spectator</option>
            </select>
          </div>
          <div class="field">
            <label for="prop-pvp">PvP</label>
            <select id="prop-pvp"><option value="true">true</option><option value="false">false</option></select>
          </div>
          <div class="field">
            <label for="prop-online-mode">Online Mode</label>
            <select id="prop-online-mode"><option value="true">true</option><option value="false">false</option></select>
          </div>
          <div class="field"><label for="prop-view-distance">View Distance</label><input type="text" id="prop-view-distance"></div>
          <div class="field"><label for="prop-simulation-distance">Simulation Distance</label><input type="text" id="prop-simulation-distance"></div>
          <div class="field">
            <label for="prop-white-list">Whitelist</label>
            <select id="prop-white-list"><option value="false">false</option><option value="true">true</option></select>
          </div>
          <div class="field"><label for="prop-server-port">Server Port</label><input type="text" id="prop-server-port"></div>
        </div>
        <div class="row">
          <button type="submit" class="primary">Save server.properties</button>
          <span class="muted" style="font-size:12px;">Restart the server for property changes to take effect.</span>
        </div>
      </form>
    </div>
  </section>

  <!-- Manager CLI -->
  <section id="panel-cli" class="panel">
    <div class="card">
      <div class="card-header">
        <h2>Manager CLI (mc-manager.sh)</h2>
        <span class="pill info">Direct CLI Control</span>
      </div>
      <div class="row" style="margin-bottom:12px;">
        <button class="small" onclick="runQuickCli('status')">status</button>
        <button class="small" onclick="runQuickCli('stats')">stats</button>
        <button class="small" onclick="runQuickCli('loaders')">loaders</button>
        <button class="small" onclick="runQuickCli('loaders installed')">loaders installed</button>
        <button class="small" onclick="runQuickCli('world list')">world list</button>
        <button class="small" onclick="runQuickCli('mods list')">mods list</button>
        <button class="small" onclick="runQuickCli('backups')">backups</button>
        <button class="small" onclick="runQuickCli('logs 50')">logs 50</button>
        <button class="small" onclick="runQuickCli('help')">help</button>
      </div>
      <pre id="cli-output" class="console">Ready. Type any mc-manager.sh command below (e.g. "status", "loaders installed", "world list", "install paper latest", "switch pumpkin").</pre>
      <form class="cmd-bar" onsubmit="runCliCommand(event)">
        <input type="text" id="cli-input" placeholder="./scripts/mc-manager.sh <command> (e.g. status, switch paper, world use survival)" autocomplete="off">
        <button type="submit" class="primary">Run</button>
      </form>
    </div>
  </section>
</main>

<div id="toast"></div>

<div id="token-modal" class="modal-backdrop">
  <div class="modal">
    <h3>Authentication Required</h3>
    <p>Enter the configured <code>UI_TOKEN</code> to access this dashboard.</p>
    <form onsubmit="submitToken(event)">
      <input type="password" id="token-input" placeholder="UI_TOKEN" required>
      <button type="submit" class="primary" style="width:100%">Unlock Dashboard</button>
    </form>
  </div>
</div>

<script>
  let rawLogs = "";
  let cmdHistory = [];
  let cmdIndex = -1;
  let serverRunning = false;
  let toastTimer = null;

  function getToken() {
    return sessionStorage.getItem("mc_ui_token") || "";
  }

  function showToast(msg, isErr = false) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.className = isErr ? "err" : "ok";
    el.style.display = "block";
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.style.display = "none"; }, 4000);
  }

  async function api(path, options = {}) {
    const headers = Object.assign({}, options.headers || {});
    const token = getToken();
    if (token) headers["X-UI-Token"] = token;
    const resp = await fetch(path, Object.assign({}, options, { headers }));
    if (resp.status === 401) {
      document.getElementById("token-modal").classList.add("open");
      throw new Error("Authentication required");
    }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || data.output || `Request failed (${resp.status})`);
    }
    return data;
  }

  async function submitToken(e) {
    e.preventDefault();
    const val = document.getElementById("token-input").value.trim();
    sessionStorage.setItem("mc_ui_token", val);
    document.getElementById("token-modal").classList.remove("open");
    await refreshAll();
  }

  document.querySelectorAll(".tab").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
      document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById("panel-" + btn.dataset.tab).classList.add("active");
      if (btn.dataset.tab === "worlds") loadWorlds();
      if (btn.dataset.tab === "mods") loadMods();
      if (btn.dataset.tab === "backups") loadBackups();
      if (btn.dataset.tab === "fabric") {
        loadInstalledLoaders();
        loadFabricVersions();
      }
      if (btn.dataset.tab === "settings") loadSettings();
    });
  });

  function setBusy(busy) {
    ["btn-start", "btn-stop", "btn-restart", "btn-backup"].forEach(id => {
      document.getElementById(id).disabled = busy;
    });
  }

  function renderDisk(kind, disk) {
    const value = document.getElementById(`stat-${kind}-disk`);
    const meter = document.getElementById(`${kind}-disk-meter`);
    const detail = document.getElementById(`${kind}-disk-detail`);
    if (!disk || disk.totalBytes <= 0) {
      value.textContent = "Unavailable";
      meter.hidden = true;
      detail.textContent = "";
      return;
    }
    const percentUsed = Math.round(100 * (1 - disk.freeBytes / disk.totalBytes));
    const gib = bytes => (bytes / (1024 ** 3)).toFixed(1) + " GiB";
    value.textContent = gib(disk.freeBytes);
    meter.hidden = false;
    meter.value = percentUsed;
    meter.classList.toggle("low-space", percentUsed >= 90);
    detail.textContent = `${percentUsed}% used · ${gib(disk.totalBytes)} total` + (percentUsed >= 90 ? " · Low space" : "");
  }

  async function loadStatus() {
    try {
      const data = await api("/api/status");
      serverRunning = data.running;
      const pill = document.getElementById("status-pill");
      pill.className = "pill " + (data.running ? "running" : "stopped");
      pill.innerHTML = `<span class="dot"></span>${data.running ? "RUNNING" : "STOPPED"}`;
      document.getElementById("subtitle").textContent =
        `${(data.serverType || "fabric").toUpperCase()} • ${data.activeWorld || "world"}` +
        (data.serverType === "pumpkin" ? " • Native Rust" : ` • ${data.config.minRam}/${data.config.maxRam}`) +
        (data.session ? ` • ${data.session}` : "");

      const p = data.process;
      document.getElementById("stat-loader").textContent = (data.serverType || "fabric").toUpperCase();
      document.getElementById("stat-world").textContent = data.activeWorld || "world";
      document.getElementById("stat-cpu").textContent = p ? `${p.cpu}%` : "—";
      document.getElementById("stat-mem").textContent = p ? `${p.mem}%` : "—";
      document.getElementById("stat-rss").textContent = p ? `${Math.round(Number(p.rss) / 1024)} MB` : "—";
      document.getElementById("stat-uptime").textContent = p ? p.elapsed : "—";
      document.getElementById("stat-mods").textContent = `${data.enabledMods}/${data.totalMods}`;
      document.getElementById("stat-backups").textContent = String(data.backupCount);
      renderDisk("server", data.storage?.server);
      renderDisk("backup", data.storage?.backups);
      document.getElementById("worlds-tab-count").textContent = `(${data.worldCount ?? 0})`;
      document.getElementById("mods-tab-count").textContent = `(${data.totalMods})`;
      document.getElementById("backups-tab-count").textContent = `(${data.backupCount})`;

      const notice = document.getElementById("eula-notice");
      if (data.serverType !== "pumpkin" && (data.eula === "declined" || data.eula === "missing")) {
        notice.style.display = "block";
        notice.textContent = data.eula === "declined"
          ? `Mojang EULA is set to eula=false in ${data.config.mcDir}/eula.txt. Set eula=true before starting.`
          : `No server JAR / eula.txt found yet in ${data.config.mcDir}. Use the Server Setup tab to install.`;
      } else {
        notice.style.display = "none";
      }

      const cfg = document.getElementById("config-grid");
      const pairs = [
        ["Active Loader", `${data.serverType || "fabric"} (${data.serverEntry || data.config.serverJar})`],
        ["Server Directory", data.config.mcDir],
        ["Backup Directory", data.config.backupDir],
        ["Server JAR", data.config.serverJar],
        ["RAM Allocation", `${data.config.minRam} → ${data.config.maxRam}`],
        ["Screen Session", data.config.screenName],
        ["Default MC Version", data.config.mcVersion],
        ["Default Fabric Loader", data.config.loaderVersion],
      ];
      cfg.innerHTML = pairs.map(([k, v]) =>
        `<div class="kv"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div></div>`
      ).join("");
    } catch (err) {
      const pill = document.getElementById("status-pill");
      pill.className = "pill";
      pill.textContent = "STATUS UNKNOWN";
      if (err.message !== "Authentication required") showToast(err.message, true);
    }
  }

  function esc(s) {
    return String(s).replace(/[&<>"']/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
  }

  async function loadLogs() {
    try {
      const lines = document.getElementById("log-lines").value;
      const data = await api(`/api/logs?lines=${encodeURIComponent(lines)}`);
      rawLogs = data.logs || "";
      renderLogs();
    } catch (err) {
      if (err.message !== "Authentication required") {
        document.getElementById("console-output").textContent = err.message;
      }
    }
  }

  function renderLogs() {
    const out = document.getElementById("console-output");
    const filter = document.getElementById("log-filter").value.trim().toLowerCase();
    const atBottom = out.scrollHeight - out.scrollTop - out.clientHeight < 40;
    if (!rawLogs) {
      out.textContent = "(no log output yet)";
      return;
    }
    if (!filter) {
      out.textContent = rawLogs;
    } else {
      const matched = rawLogs.split("\n").filter(l => l.toLowerCase().includes(filter));
      out.textContent = matched.length ? matched.join("\n") : "(no lines match filter)";
    }
    if (atBottom) out.scrollTop = out.scrollHeight;
  }

  async function sendConsoleCmd(e) {
    e.preventDefault();
    const input = document.getElementById("cmd-input");
    const cmd = input.value.trim();
    if (!cmd) return;
    try {
      await api("/api/cmd", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cmd }),
      });
      cmdHistory.unshift(cmd);
      cmdIndex = -1;
      input.value = "";
      showToast(`Sent: ${cmd}`);
      setTimeout(loadLogs, 600);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  document.getElementById("cmd-input").addEventListener("keydown", e => {
    if (e.key === "ArrowUp" && cmdHistory.length) {
      e.preventDefault();
      cmdIndex = Math.min(cmdIndex + 1, cmdHistory.length - 1);
      e.target.value = cmdHistory[cmdIndex];
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      cmdIndex = Math.max(cmdIndex - 1, -1);
      e.target.value = cmdIndex >= 0 ? cmdHistory[cmdIndex] : "";
    }
  });

  async function serverAction(action, confirmFirst = false) {
    if (confirmFirst && !confirm(`Are you sure you want to ${action} the server?`)) return;
    setBusy(true);
    try {
      showToast(`Running ${action}...`);
      const data = await api(`/api/action/${action}`, { method: "POST" });
      showToast(data.output || `${action} complete`);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      setBusy(false);
      await loadStatus();
      await loadLogs();
    }
  }

  async function createBackup() {
    setBusy(true);
    try {
      showToast("Creating backup...");
      const data = await api("/api/backups", { method: "POST" });
      showToast(data.output || "Backup created");
      await loadBackups();
      await loadStatus();
    } catch (err) {
      showToast(err.message, true);
    } finally {
      setBusy(false);
    }
  }

  async function loadMods() {
    try {
      const data = await api("/api/mods");
      const tbody = document.getElementById("mods-tbody");
      if (!data.mods.length) {
        tbody.innerHTML = `<tr><td colspan="5" class="empty">No mods installed in mods/ yet.</td></tr>`;
        return;
      }
      tbody.innerHTML = data.mods.map(m => `
        <tr>
          <td class="mono">${esc(m.name)}</td>
          <td><span class="pill ${m.enabled ? "running" : "warn"}">${m.enabled ? "Enabled" : "Disabled"}</span></td>
          <td class="mono muted">${esc(m.size)}</td>
          <td class="muted">${esc(m.modified)}</td>
          <td style="text-align:right">
            <button class="small" data-action="toggle-mod" data-name="${esc(m.name)}" data-enable="${!m.enabled}">${m.enabled ? "Disable" : "Enable"}</button>
            <button class="small danger" data-action="remove-mod" data-name="${esc(m.name)}">Remove</button>
          </td>
        </tr>
      `).join("");
    } catch (err) {
      if (err.message !== "Authentication required") showToast(err.message, true);
    }
  }

  async function toggleMod(name, enable) {
    try {
      await api("/api/mods/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, enable }),
      });
      showToast(`${enable ? "Enabled" : "Disabled"} ${name}`);
      await loadMods();
      await loadStatus();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function removeMod(name) {
    if (!confirm(`Remove mod "${name}"?`)) return;
    try {
      await api("/api/mods/remove", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      showToast(`Removed ${name}`);
      await loadMods();
      await loadStatus();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function uploadModFiles(files) {
    for (const file of files) {
      try {
        showToast(`Uploading ${file.name}...`);
        await api("/api/mods/upload", {
          method: "POST",
          headers: {
            "Content-Type": "application/octet-stream",
            "X-Filename": file.name,
          },
          body: file,
        });
        showToast(`Installed ${file.name}`);
      } catch (err) {
        showToast(err.message, true);
      }
    }
    document.getElementById("mod-file").value = "";
    await loadMods();
    await loadStatus();
  }

  async function addModUrl(e) {
    e.preventDefault();
    const input = document.getElementById("mod-url");
    const url = input.value.trim();
    try {
      showToast("Downloading mod...");
      const data = await api("/api/mods/add-url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      input.value = "";
      showToast(data.output || "Mod installed");
      await loadMods();
      await loadStatus();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  const dz = document.getElementById("mod-dropzone");
  dz.addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("dragover"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", e => {
    e.preventDefault();
    dz.classList.remove("dragover");
    if (e.dataTransfer.files.length) uploadModFiles(e.dataTransfer.files);
  });

  async function loadBackups() {
    try {
      const data = await api("/api/backups");
      const tbody = document.getElementById("backups-tbody");
      if (!data.backups.length) {
        tbody.innerHTML = `<tr><td colspan="4" class="empty">No backups found yet.</td></tr>`;
        return;
      }
      tbody.innerHTML = data.backups.map(b => `
        <tr>
          <td class="mono">${esc(b.name)}</td>
          <td class="mono muted">${esc(b.size)}</td>
          <td class="muted">${esc(b.modified)}</td>
          <td style="text-align:right">
            <button class="small danger" data-action="restore-backup" data-name="${esc(b.name)}">Restore</button>
          </td>
        </tr>
      `).join("");
    } catch (err) {
      if (err.message !== "Authentication required") showToast(err.message, true);
    }
  }

  async function restoreBackup(name) {
    if (serverRunning) {
      showToast("Stop the server before restoring a backup.", true);
      return;
    }
    if (!confirm(`Restore "${name}"? Current files in MC_DIR will be overwritten.`)) return;
    try {
      const data = await api("/api/backups/restore", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      showToast(data.output || "Backup restored");
      await loadStatus();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function fillSelect(id, list) {
    const sel = document.getElementById(id);
    const current = sel.value || "latest";
    const opts = ['<option value="latest">latest (stable)</option>']
      .concat(list.map(item => `<option value="${esc(item.version)}">${esc(item.version)}</option>`));
    sel.innerHTML = opts.join("");
    if ([...sel.options].some(o => o.value === current)) sel.value = current;
  }

  async function loadFabricVersions() {
    try {
      const data = await api("/api/fabric/versions");
      fillSelect("fabric-mc", data.game || []);
      fillSelect("fabric-loader", data.loader || []);
      fillSelect("fabric-installer", data.installer || []);
    } catch (err) {
      if (err.message !== "Authentication required") {
        showToast("Could not load Fabric versions: " + err.message, true);
      }
    }
  }

  function onLoaderTypeChange() {
    const type = document.getElementById("loader-type").value;
    const isFabric = type === "fabric";
    const needsLoader = type === "quilt" || type === "forge" || type === "neoforge";
    document.getElementById("field-fabric-mc").style.display = isFabric ? "" : "none";
    document.getElementById("field-fabric-loader").style.display = isFabric ? "" : "none";
    document.getElementById("field-fabric-installer").style.display = isFabric ? "" : "none";
    document.getElementById("field-generic-mc").style.display = isFabric ? "none" : "";
    document.getElementById("field-generic-loader").style.display = needsLoader ? "" : "none";
    document.getElementById("label-generic-mc").textContent =
      type === "pumpkin" ? "Pumpkin Release Tag" : "Minecraft Version";
    document.getElementById("loader-hint").textContent =
      type === "pumpkin"
        ? "Native Rust binary — no Java or EULA required. Downloads the matching Linux release from Pumpkin-MC/Pumpkin."
        : "Backs up and restarts automatically if the server is running.";
  }

  async function loadWorlds() {
    try {
      const data = await api("/api/worlds");
      document.getElementById("active-world-pill").textContent = `Active: ${data.activeWorld || "world"}`;
      const tbody = document.getElementById("worlds-tbody");
      if (!data.worlds.length) {
        tbody.innerHTML = `<tr><td colspan="5" class="empty">No worlds found yet. Create one above or start the server.</td></tr>`;
        return;
      }
      tbody.innerHTML = data.worlds.map(w => `
        <tr>
          <td class="mono">${esc(w.name)}</td>
          <td><span class="pill ${w.active ? "running" : "info"}">${w.active ? "Active" : (w.hasLevelDat ? "Ready" : "Empty")}</span></td>
          <td class="mono muted">${esc(w.size)}</td>
          <td class="muted">${esc(w.modified)}</td>
          <td style="text-align:right">
            ${w.active
              ? '<span class="muted" style="font-size:12px;">Selected</span>'
              : `<button class="small primary" data-action="use-world" data-name="${esc(w.name)}">Use World</button>`}
          </td>
        </tr>
      `).join("");
    } catch (err) {
      if (err.message !== "Authentication required") showToast(err.message, true);
    }
  }

  async function useWorld(name) {
    if (serverRunning) {
      showToast("Stop the server before switching worlds.", true);
      return;
    }
    try {
      const data = await api("/api/worlds/use", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      showToast(data.output || `Active world set to ${name}`);
      await Promise.all([loadWorlds(), loadStatus()]);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function createWorld(e) {
    e.preventDefault();
    if (serverRunning) {
      showToast("Stop the server before creating a new world.", true);
      return;
    }
    const nameEl = document.getElementById("new-world-name");
    const seedEl = document.getElementById("new-world-seed");
    const name = nameEl.value.trim();
    const seed = seedEl.value.trim();
    if (!name) return;
    try {
      const data = await api("/api/worlds/create", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, seed }),
      });
      nameEl.value = "";
      seedEl.value = "";
      showToast(data.output || `Created world ${name}`);
      await Promise.all([loadWorlds(), loadStatus()]);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function loadInstalledLoaders() {
    try {
      const data = await api("/api/loaders");
      const tbody = document.getElementById("installed-loaders-tbody");
      const installed = data.installed || [];
      if (!installed.length) {
        tbody.innerHTML = `<tr><td colspan="5" class="empty">No loaders installed yet. Install one below.</td></tr>`;
        return;
      }
      tbody.innerHTML = installed.map(item => `
        <tr>
          <td class="mono">${esc(item.type)}</td>
          <td class="mono muted">${esc(item.version || "installed")}</td>
          <td class="mono muted">${esc(item.entry)}</td>
          <td><span class="pill ${item.active ? "running" : "info"}">${item.active ? "Active" : "Installed"}</span></td>
          <td style="text-align:right">
            ${item.active
              ? '<span class="muted" style="font-size:12px;">In Use</span>'
              : `<button class="small primary" data-action="switch-loader" data-name="${esc(item.type)}">Switch</button>`}
          </td>
        </tr>
      `).join("");
    } catch (err) {
      if (err.message !== "Authentication required") showToast(err.message, true);
    }
  }

  async function switchLoader(type) {
    if (serverRunning) {
      showToast("Stop the server before switching loaders.", true);
      return;
    }
    try {
      const data = await api("/api/loaders/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type }),
      });
      showToast(data.output || `Switched to ${type}`);
      await Promise.all([loadInstalledLoaders(), loadStatus()]);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function installServer() {
    const type = document.getElementById("loader-type").value;
    const isFabric = type === "fabric";
    const mc = isFabric
      ? document.getElementById("fabric-mc").value
      : (document.getElementById("generic-mc").value.trim() || "latest");
    const loader = isFabric
      ? document.getElementById("fabric-loader").value
      : (document.getElementById("generic-loader").value.trim() || "latest");
    const installer = isFabric ? document.getElementById("fabric-installer").value : "latest";
    const out = document.getElementById("fabric-output");
    out.style.display = "block";
    out.textContent = `Installing ${type} (${mc})...`;
    try {
      const data = await api("/api/server/install", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type, mc, loader, installer }),
      });
      out.textContent = data.output || "Done.";
      showToast(`${type} installed successfully`);
      await Promise.all([loadInstalledLoaders(), loadStatus()]);
    } catch (err) {
      out.textContent = err.message;
      showToast(err.message, true);
    }
  }

  const ENV_FIELD_IDS = [
    "MIN_RAM", "MAX_RAM", "EXTRA_JVM_FLAGS", "SCREEN_NAME", "KEEP_BACKUPS",
    "BACKUP_ON_RESTART", "STOP_TIMEOUT", "START_WAIT", "MC_VERSION",
    "WEBHOOK_URL", "JAR_DOWNLOAD_URL", "JAR_SHA256"
  ];
  const PROP_FIELD_IDS = [
    "motd", "max-players", "difficulty", "gamemode", "pvp",
    "online-mode", "view-distance", "simulation-distance", "white-list", "server-port"
  ];
  let cliHistory = [];
  let cliIndex = -1;

  const AIKARS_FLAGS =
    "-XX:+UnlockExperimentalVMOptions -XX:G1NewSizePercent=30 -XX:G1MaxNewSizePercent=40 " +
    "-XX:G1HeapRegionSize=8M -XX:G1ReservePercent=20 -XX:G1HeapWastePercent=5 " +
    "-XX:G1MixedGCCountTarget=4 -XX:InitiatingHeapOccupancyPercent=15 " +
    "-XX:G1MixedGCLiveThresholdPercent=90 -XX:G1RSetUpdatingPauseTimePercent=5 " +
    "-XX:SurvivorRatio=32 -XX:+PerfDisableSharedMem -XX:MaxTenuringThreshold=1";

  function applyRamPreset(minRam, maxRam) {
    document.getElementById("cfg-MIN_RAM").value = minRam;
    document.getElementById("cfg-MAX_RAM").value = maxRam;
    showToast(`Preset selected: ${minRam} / ${maxRam} (click Save to apply)`);
  }

  function applyAikarsFlags() {
    document.getElementById("cfg-EXTRA_JVM_FLAGS").value = AIKARS_FLAGS;
    showToast("Aikar's JVM flags filled in (click Save to apply)");
  }

  function renderSystemMemory(mem) {
    const box = document.getElementById("sys-mem-box");
    if (!box) return;
    if (!mem || !mem.totalMb) {
      box.style.display = "none";
      return;
    }
    box.style.display = "block";
    const pct = Math.min(100, Math.round((mem.usedMb / mem.totalMb) * 100));
    const totalGb = (mem.totalMb / 1024).toFixed(1);
    const usedGb = (mem.usedMb / 1024).toFixed(1);
    const availGb = (mem.availableMb / 1024).toFixed(1);
    document.getElementById("sys-mem-label").textContent = `Host System RAM (${pct}% used)`;
    document.getElementById("sys-mem-values").textContent = `${usedGb} GB used • ${availGb} GB free • ${totalGb} GB total`;
    document.getElementById("sys-mem-fill").style.width = `${pct}%`;
  }

  function renderEulaBadge(status) {
    const pill = document.getElementById("props-eula-pill");
    const btn = document.getElementById("btn-accept-eula");
    if (!pill || !btn) return;
    const label = status || "unknown";
    pill.textContent = `EULA: ${label}`;
    pill.className = "pill " + (label === "accepted" ? "running" : "warn");
    btn.style.display = label === "accepted" ? "none" : "";
  }

  async function loadSettings() {
    try {
      const data = await api("/api/settings");
      const env = data.env || {};
      const props = data.properties || {};
      if (data.configFile) {
        const pill = document.getElementById("settings-cfg-pill");
        if (pill) pill.textContent = data.configFile;
      }
      renderSystemMemory(data.systemMemory);
      renderEulaBadge(data.eula);
      ENV_FIELD_IDS.forEach(k => {
        const el = document.getElementById("cfg-" + k);
        if (el && env[k] !== undefined) el.value = env[k];
      });
      PROP_FIELD_IDS.forEach(k => {
        const el = document.getElementById("prop-" + k);
        if (el && props[k] !== undefined) el.value = props[k];
      });
    } catch (err) {
      if (err.message !== "Authentication required") showToast(err.message, true);
    }
  }

  async function acceptEula() {
    if (!confirm("Accept the Mojang Minecraft EULA (sets eula=true)?")) return;
    try {
      const data = await api("/api/settings/properties", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ acceptEula: true }),
      });
      renderEulaBadge(data.eula);
      showToast(data.output || "EULA accepted");
      await loadStatus();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function saveEnvSettings(e, restartAfter = false) {
    if (e && e.preventDefault) e.preventDefault();
    const payload = {};
    ENV_FIELD_IDS.forEach(k => {
      const el = document.getElementById("cfg-" + k);
      if (el) payload[k] = el.value.trim();
    });
    try {
      const data = await api("/api/settings/env", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast(data.output || "Settings saved");
      await loadStatus();
      if (restartAfter && serverRunning) {
        await serverAction("restart", false);
      }
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function saveServerProps(e) {
    e.preventDefault();
    const payload = {};
    PROP_FIELD_IDS.forEach(k => {
      const el = document.getElementById("prop-" + k);
      if (el) payload[k] = el.value.trim();
    });
    try {
      const data = await api("/api/settings/properties", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast(data.output || "Saved server.properties");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function executeCli(command) {
    const out = document.getElementById("cli-output");
    out.textContent = `$ ./scripts/mc-manager.sh ${command}\nRunning...`;
    try {
      const data = await api("/api/cli", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ command }),
      });
      out.textContent = `$ ./scripts/mc-manager.sh ${command}\n\n${data.output || "(no output)"}`;
      out.scrollTop = out.scrollHeight;
      if (!data.ok) showToast(`Command exited with code ${data.exitCode}`, true);
      await loadStatus();
    } catch (err) {
      out.textContent = `$ ./scripts/mc-manager.sh ${command}\n\nError: ${err.message}`;
      showToast(err.message, true);
    }
  }

  function runQuickCli(command) {
    document.getElementById("cli-input").value = command;
    executeCli(command);
  }

  async function runCliCommand(e) {
    e.preventDefault();
    const input = document.getElementById("cli-input");
    const cmd = input.value.trim();
    if (!cmd) return;
    cliHistory.unshift(cmd);
    cliIndex = -1;
    input.value = "";
    await executeCli(cmd);
  }

  document.getElementById("cli-input").addEventListener("keydown", e => {
    if (e.key === "ArrowUp" && cliHistory.length) {
      e.preventDefault();
      cliIndex = Math.min(cliIndex + 1, cliHistory.length - 1);
      e.target.value = cliHistory[cliIndex];
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      cliIndex = Math.max(cliIndex - 1, -1);
      e.target.value = cliIndex >= 0 ? cliHistory[cliIndex] : "";
    }
  });

  document.addEventListener("click", e => {
    const btn = e.target.closest("button[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    const name = btn.dataset.name;
    if (action === "toggle-mod") toggleMod(name, btn.dataset.enable === "true");
    if (action === "remove-mod") removeMod(name);
    if (action === "restore-backup") restoreBackup(name);
    if (action === "use-world") useWorld(name);
    if (action === "switch-loader") switchLoader(name);
  });

  async function refreshAll() {
    await Promise.all([loadStatus(), loadLogs()]);
  }

  refreshAll();
  let polling = false;
  setInterval(async () => {
    if (polling || !document.getElementById("auto-refresh").checked) return;
    polling = true;
    try {
      const requests = [loadStatus()];
      if (document.getElementById("panel-overview").classList.contains("active")) {
        requests.push(loadLogs());
      }
      await Promise.all(requests);
    } finally {
      polling = false;
    }
  }, 5000);
</script>
</body>
</html>
"""


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:",
        )

    def _write_body(self, body: bytes) -> None:
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        self._write_body(body)

    def _send_html(self, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        self._write_body(body)

    def _check_same_origin(self) -> bool:
        origin = self.headers.get("Origin", "").strip()
        if not origin:
            return True
        host = self.headers.get("Host", "").strip()
        parsed_origin = urllib.parse.urlparse(origin)
        if parsed_origin.scheme in ("http", "https") and parsed_origin.netloc and host:
            if parsed_origin.netloc.lower() == host.lower():
                return True
        self._send_json(403, {"error": "Cross-origin request rejected"})
        return False

    def _check_auth(self) -> bool:
        if not UI_TOKEN:
            return True
        provided = self.headers.get("X-UI-Token", "")
        if hmac.compare_digest(provided.encode("utf-8"), UI_TOKEN.encode("utf-8")):
            return True
        self._send_json(401, {"error": "Unauthorized"})
        return False

    def _read_json(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            self._send_json(400, {"error": "Invalid Content-Length"})
            return None
        if length < 0 or length > MAX_JSON_BYTES:
            self._send_json(413, {"error": "Payload too large"})
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"error": "Invalid JSON"})
            return None
        if not isinstance(data, dict):
            self._send_json(400, {"error": "Expected JSON object"})
            return None
        return data

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            self._send_html(INDEX_HTML)
            return

        if not path.startswith("/api/"):
            self._send_json(404, {"error": "Not found"})
            return

        if not self._check_auth():
            return

        if path == "/api/status":
            code, out, err = run_manager(["stats"], timeout=15)
            info = parse_stats_output(out)
            mods = list_mods()
            backups = list_backups()
            active_type, active_entry = read_active_server_state()
            installed_loaders = list_installed_loaders()
            worlds = list_worlds(include_sizes=False)
            active_world = get_active_world()
            info.update(
                {
                    "ok": code == 0,
                    "error": err.strip() if code != 0 else "",
                    "serverType": active_type,
                    "serverEntry": active_entry,
                    "activeWorld": active_world,
                    "worldCount": len(worlds),
                    "installedLoaders": len(installed_loaders),
                    "eula": get_eula_status(),
                    "totalMods": len(mods),
                    "enabledMods": sum(1 for m in mods if m["enabled"]),
                    "backupCount": len(backups),
                    "storage": {"server": get_disk_usage(MC_DIR), "backups": get_disk_usage(BACKUP_DIR)},
                    "config": {
                        "mcDir": str(MC_DIR),
                        "backupDir": str(BACKUP_DIR),
                        "serverType": active_type,
                        "serverJar": SERVER_JAR,
                        "minRam": MIN_RAM,
                        "maxRam": MAX_RAM,
                        "screenName": SCREEN_NAME,
                        "mcVersion": MC_VERSION,
                        "loaderVersion": FABRIC_LOADER_VERSION,
                        "fabricMetaUrl": FABRIC_META_URL,
                    },
                }
            )
            self._send_json(200 if code == 0 else 503, info)
            return

        if path == "/api/loaders":
            active_type, active_entry = read_active_server_state()
            self._send_json(
                200,
                {
                    "activeType": active_type,
                    "activeEntry": active_entry,
                    "loaders": SUPPORTED_LOADERS,
                    "installed": list_installed_loaders(),
                },
            )
            return

        if path == "/api/worlds":
            self._send_json(200, {"activeWorld": get_active_world(), "worlds": list_worlds()})
            return

        if path == "/api/logs":
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                lines = max(1, min(1000, int(qs.get("lines", ["100"])[0])))
            except ValueError:
                lines = 100
            log_file = MC_DIR / "logs" / "latest.log"
            if not log_file.is_file():
                self._send_json(200, {"logs": ""})
                return
            code, out, err = run_manager(["logs", str(lines)], timeout=10)
            if code != 0:
                self._send_json(500, {"error": err.strip() or "Failed to read logs"})
                return
            self._send_json(200, {"logs": out})
            return

        if path == "/api/mods":
            self._send_json(200, {"mods": list_mods()})
            return

        if path == "/api/backups":
            self._send_json(200, {"backups": list_backups()})
            return

        if path == "/api/fabric/versions":
            try:
                versions = fetch_fabric_versions()
                self._send_json(200, versions)
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                self._send_json(502, {"error": f"Fabric Meta API error: {exc}"})
            return

        if path == "/api/settings":
            self._send_json(
                200,
                {
                    "env": load_env_settings(),
                    "properties": load_server_properties(),
                    "eula": get_eula_status(),
                    "configFile": str(get_config_file_path()),
                    "systemMemory": get_system_memory(),
                },
            )
            return

        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if not path.startswith("/api/"):
            self._send_json(404, {"error": "Not found"})
            return
        if not self._check_auth():
            return
        if not self._check_same_origin():
            return

        if path in ("/api/action/start", "/api/action/stop", "/api/action/restart"):
            action = path.rsplit("/", 1)[-1]
            code, out, err = run_manager([action], timeout=180)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 500, {"ok": code == 0, "output": combined})
            return

        if path == "/api/cmd":
            body = self._read_json()
            if body is None:
                return
            cmd = str(body.get("cmd", "")).strip()
            if not cmd or len(cmd) > 500:
                self._send_json(400, {"error": "Command must be 1-500 characters"})
                return
            if CONTROL_CHARS_RE.search(cmd):
                self._send_json(400, {"error": "Command must not contain control characters or newlines"})
                return
            code, out, err = run_manager(["cmd", cmd], timeout=15)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 500, {"ok": code == 0, "output": combined})
            return

        if path == "/api/backups":
            code, out, err = run_manager(["backup"], timeout=300)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 500, {"ok": code == 0, "output": combined})
            return

        if path == "/api/backups/restore":
            body = self._read_json()
            if body is None:
                return
            name = str(body.get("name", "")).strip()
            if not is_safe_filename(name) or not name.endswith(".tar.gz"):
                self._send_json(400, {"error": "Invalid backup filename"})
                return
            code, out, err = run_manager(["restore", name], timeout=300)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 400, {"ok": code == 0, "output": combined})
            return

        if path == "/api/mods/toggle":
            body = self._read_json()
            if body is None:
                return
            name = str(body.get("name", "")).strip()
            enable = body.get("enable", True)
            if not isinstance(enable, bool):
                self._send_json(400, {"error": "enable must be a boolean"})
                return
            if not is_safe_filename(name):
                self._send_json(400, {"error": "Invalid mod filename"})
                return
            action = "enable" if enable else "disable"
            code, out, err = run_manager(["mods", action, name], timeout=15)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 400, {"ok": code == 0, "output": combined})
            return

        if path == "/api/mods/remove":
            body = self._read_json()
            if body is None:
                return
            name = str(body.get("name", "")).strip()
            if not is_safe_filename(name) or not (name.endswith(".jar") or name.endswith(".jar.disabled")):
                self._send_json(400, {"error": "Invalid mod filename"})
                return
            code, out, err = run_manager(["mods", "remove", name], timeout=15)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 400, {"ok": code == 0, "output": combined})
            return

        if path == "/api/mods/add-url":
            body = self._read_json()
            if body is None:
                return
            url = str(body.get("url", "")).strip()
            if not (url.startswith("http://") or url.startswith("https://")):
                self._send_json(400, {"error": "URL must start with http:// or https://"})
                return
            code, out, err = run_manager(["mods", "add", url], timeout=120)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 400, {"ok": code == 0, "output": combined})
            return

        if path == "/api/mods/upload":
            filename = self.headers.get("X-Filename", "").strip()
            if not is_safe_filename(filename) or not filename.endswith(".jar"):
                self._send_json(400, {"error": "Filename must be a safe .jar name"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or "0")
            except ValueError:
                self._send_json(400, {"error": "Invalid Content-Length"})
                return
            if length <= 0 or length > MAX_UPLOAD_BYTES:
                self._send_json(413, {"error": "Upload size must be between 1 byte and 200 MiB"})
                return
            mods_dir = MC_DIR / "mods"
            mods_dir.mkdir(parents=True, exist_ok=True)
            target = mods_dir / filename
            if target.exists():
                self._send_json(409, {"error": "A mod with that filename already exists"})
                return
            fd, tmp_name = tempfile.mkstemp(prefix=".upload-", suffix=".jar", dir=mods_dir)
            tmp_path = Path(tmp_name)
            try:
                remaining = length
                with os.fdopen(fd, "wb") as out_f:
                    while remaining > 0:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            break
                        out_f.write(chunk)
                        remaining -= len(chunk)
                if remaining != 0:
                    raise ValueError("Incomplete upload")
                if not validate_zip_file(tmp_path):
                    raise ValueError("Uploaded file is not a valid JAR/ZIP archive")
                try:
                    # Hard-link creation is atomic and fails rather than replacing an existing mod.
                    os.link(tmp_path, target)
                except FileExistsError:
                    self._send_json(409, {"error": "A mod with that filename already exists"})
                    return
            except (OSError, ValueError) as exc:
                self._send_json(400, {"error": str(exc)})
                return
            finally:
                tmp_path.unlink(missing_ok=True)
            self._send_json(200, {"ok": True, "output": f"Installed mod: {filename}"})
            return

        if path == "/api/server/install":
            body = self._read_json()
            if body is None:
                return
            stype = str(body.get("type", "fabric")).strip().lower()
            if stype not in SUPPORTED_LOADER_IDS:
                self._send_json(400, {"error": f"Unsupported loader type: {stype}"})
                return
            mc = str(body.get("mc", "latest")).strip() or "latest"
            loader = str(body.get("loader", "latest")).strip() or "latest"
            installer = str(body.get("installer", "latest")).strip() or "latest"
            for label, val in (("mc", mc), ("loader", loader), ("installer", installer)):
                if not SAFE_VERSION_RE.match(val):
                    self._send_json(400, {"error": f"Invalid {label} version"})
                    return
            args = ["install", stype, mc]
            if stype in ("fabric", "quilt"):
                args.extend([loader, installer])
            elif stype in ("forge", "neoforge"):
                args.append(loader)
            code, out, err = run_manager(args, timeout=300)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 500, {"ok": code == 0, "output": combined})
            return

        if path == "/api/fabric/install":
            body = self._read_json()
            if body is None:
                return
            mc = str(body.get("mc", "latest")).strip() or "latest"
            loader = str(body.get("loader", "latest")).strip() or "latest"
            installer = str(body.get("installer", "latest")).strip() or "latest"
            for label, val in (("mc", mc), ("loader", loader), ("installer", installer)):
                if not SAFE_VERSION_RE.match(val):
                    self._send_json(400, {"error": f"Invalid {label} version"})
                    return
            code, out, err = run_manager(["fabric-install", mc, loader, installer], timeout=300)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 500, {"ok": code == 0, "output": combined})
            return

        if path == "/api/loaders/switch":
            body = self._read_json()
            if body is None:
                return
            stype = str(body.get("type", "")).strip().lower()
            if stype not in SUPPORTED_LOADER_IDS:
                self._send_json(400, {"error": f"Unsupported loader type: {stype}"})
                return
            code, out, err = run_manager(["switch", stype], timeout=15)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 400, {"ok": code == 0, "output": combined})
            return

        if path == "/api/worlds/use":
            body = self._read_json()
            if body is None:
                return
            name = str(body.get("name", "")).strip()
            if not is_safe_filename(name):
                self._send_json(400, {"error": "Invalid world name"})
                return
            code, out, err = run_manager(["world", "use", name], timeout=15)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 400, {"ok": code == 0, "output": combined})
            return

        if path == "/api/worlds/create":
            body = self._read_json()
            if body is None:
                return
            name = str(body.get("name", "")).strip()
            seed = str(body.get("seed", "")).strip()
            if not is_safe_filename(name):
                self._send_json(400, {"error": "Invalid world name"})
                return
            if seed and (CONTROL_CHARS_RE.search(seed) or len(seed) > 120):
                self._send_json(400, {"error": "Invalid world seed"})
                return
            args = ["world", "create", name]
            if seed:
                args.append(seed)
            code, out, err = run_manager(args, timeout=15)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200 if code == 0 else 400, {"ok": code == 0, "output": combined})
            return

        if path == "/api/settings/env":
            body = self._read_json()
            if body is None:
                return
            try:
                updates = validate_and_normalize_env(body)
                if not updates:
                    raise ValueError("No valid settings provided")
                saved = save_env_settings(updates)
            except (ValueError, OSError) as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._send_json(200, {"ok": True, "env": saved, "output": "Settings saved to .env"})
            return

        if path == "/api/settings/properties":
            body = self._read_json()
            if body is None:
                return
            try:
                notes: list[str] = []
                if "acceptEula" in body:
                    if not isinstance(body["acceptEula"], bool):
                        raise ValueError("acceptEula must be a boolean")
                    set_eula_accepted(body["acceptEula"])
                    notes.append(f"eula={'true' if body['acceptEula'] else 'false'}")
                prop_updates = {k: v for k, v in body.items() if k != "acceptEula"}
                if prop_updates:
                    saved = save_server_properties(prop_updates)
                    notes.append("server.properties")
                else:
                    saved = load_server_properties()
                if not notes:
                    raise ValueError("No property or EULA changes provided")
            except (ValueError, OSError) as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "eula": get_eula_status(),
                    "properties": saved,
                    "output": f"Saved {', '.join(notes)}",
                },
            )
            return

        if path == "/api/cli":
            body = self._read_json()
            if body is None:
                return
            raw_cmd = str(body.get("command", ""))
            try:
                tokens = parse_cli_command(raw_cmd)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            timeout = 300 if tokens[0] in ("install", "fabric-install", "update-jar", "backup", "restore", "restart") else 60
            code, out, err = run_manager(tokens, timeout=timeout)
            combined = "\n".join(p for p in (out.strip(), err.strip()) if p)
            self._send_json(200, {"ok": code == 0, "exitCode": code, "output": combined or f"(exited with code {code})"})
            return

        self._send_json(404, {"error": "Not found"})


def main() -> None:
    if not (1 <= UI_PORT <= 65535):
        raise SystemExit(f"Invalid UI_PORT: {UI_PORT}. Must be between 1 and 65535.")
    try:
        is_loopback = ipaddress.ip_address(UI_HOST.strip("[]")).is_loopback
    except ValueError:
        is_loopback = UI_HOST.lower() == "localhost"
    if not is_loopback and not UI_TOKEN:
        raise SystemExit(
            "Refusing to expose the dashboard on a non-localhost address without UI_TOKEN. "
            "Set a strong UI_TOKEN or bind UI_HOST to 127.0.0.1."
        )
    server = http.server.ThreadingHTTPServer((UI_HOST, UI_PORT), Handler)
    auth_state = "token required" if UI_TOKEN else "localhost only (no token)"
    print(f"Fabric MC Manager UI running at http://{UI_HOST}:{UI_PORT} ({auth_state})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down UI server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
