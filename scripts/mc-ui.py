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

SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._+-][A-Za-z0-9._+ -]*$")
SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9._+-]+$")
CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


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
    proc = subprocess.run(
        [str(MANAGER_SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        env=sub_env,
    )
    return proc.returncode, proc.stdout, proc.stderr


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
    entries = [
        p
        for p in BACKUP_DIR.iterdir()
        if p.is_file() and p.name.startswith("mc_backup_") and p.name.endswith(".tar.gz")
    ]
    entries.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    result: list[dict[str, Any]] = []
    for entry in entries:
        st = entry.stat()
        result.append(
            {
                "name": entry.name,
                "sizeBytes": st.st_size,
                "size": format_size(st.st_size),
                "modified": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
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


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fabric Minecraft Server Manager</title>
<style>
  :root {
    --bg: #0c1117;
    --surface: #141b24;
    --surface-2: #1b2430;
    --border: #263242;
    --text: #e6edf3;
    --muted: #8b9bb0;
    --accent: #22c55e;
    --accent-dim: rgba(34, 197, 94, 0.14);
    --danger: #ef4444;
    --danger-dim: rgba(239, 68, 68, 0.14);
    --warn: #f59e0b;
    --warn-dim: rgba(245, 158, 11, 0.14);
    --info: #38bdf8;
    --radius: 12px;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    min-height: 100vh;
  }
  header {
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 14px 24px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .logo {
    width: 34px;
    height: 34px;
    border-radius: 8px;
    background: linear-gradient(135deg, #22c55e, #15803d);
    display: grid;
    place-items: center;
    font-weight: 800;
    font-size: 16px;
    color: #052e16;
    box-shadow: 0 2px 12px rgba(34, 197, 94, 0.25);
  }
  .brand h1 {
    margin: 0;
    font-size: 16px;
    font-weight: 650;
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
    gap: 6px;
    padding: 5px 11px;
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
    border-color: rgba(34, 197, 94, 0.35);
  }
  .pill.stopped {
    color: #f87171;
    background: var(--danger-dim);
    border-color: rgba(239, 68, 68, 0.35);
  }
  .pill.warn {
    color: #fbbf24;
    background: var(--warn-dim);
    border-color: rgba(245, 158, 11, 0.35);
  }
  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: currentColor;
  }
  button, .btn {
    font-family: inherit;
    font-size: 13px;
    font-weight: 600;
    padding: 8px 14px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--text);
    cursor: pointer;
    transition: background 0.15s, border-color 0.15s, opacity 0.15s;
  }
  button:hover:not(:disabled) { border-color: #3b4d63; background: #222d3c; }
  button:disabled { opacity: 0.45; cursor: not-allowed; }
  button.primary {
    background: var(--accent);
    border-color: var(--accent);
    color: #052e16;
  }
  button.primary:hover:not(:disabled) { background: #16a34a; border-color: #16a34a; }
  button.danger {
    background: var(--danger-dim);
    border-color: rgba(239, 68, 68, 0.4);
    color: #fca5a5;
  }
  button.danger:hover:not(:disabled) { background: rgba(239, 68, 68, 0.25); }
  button.small { padding: 5px 10px; font-size: 12px; }
  main {
    max-width: 1180px;
    margin: 0 auto;
    padding: 20px 24px 48px;
  }
  .tabs {
    display: flex;
    gap: 6px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 20px;
    overflow-x: auto;
  }
  .tab {
    background: none;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 10px 16px;
    color: var(--muted);
    font-size: 14px;
  }
  .tab:hover { color: var(--text); background: none; border-bottom-color: var(--border); }
  .tab.active { color: #4ade80; border-bottom-color: var(--accent); }
  .panel { display: none; }
  .panel.active { display: block; }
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
  }
  .stat-card .label {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--muted);
    margin-bottom: 6px;
  }
  .stat-card .value {
    font-size: 20px;
    font-weight: 700;
    font-family: var(--mono);
  }
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 18px;
    margin-bottom: 18px;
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
    font-weight: 650;
  }
  .row {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }
  input[type="text"], input[type="url"], input[type="password"], select {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    color: var(--text);
    padding: 8px 11px;
    font-family: inherit;
    font-size: 13px;
  }
  input:focus, select:focus {
    outline: none;
    border-color: var(--accent);
  }
  pre.console {
    background: #070a0f;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
    margin: 0;
    height: 410px;
    overflow: auto;
    font-family: var(--mono);
    font-size: 12.5px;
    line-height: 1.5;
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
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
  }
  th {
    color: var(--muted);
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }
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
    border: 2px dashed var(--border);
    border-radius: var(--radius);
    padding: 20px;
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
  }
  .field select, .field input { width: 100%; }
  .kv-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
    gap: 10px;
  }
  .kv {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
  }
  .kv .k { font-size: 11px; color: var(--muted); margin-bottom: 3px; }
  .kv .v { font-size: 12.5px; font-family: var(--mono); word-break: break-all; }
  pre.output {
    background: #070a0f;
    border: 1px solid var(--border);
    border-radius: 8px;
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
    bottom: 20px;
    right: 20px;
    background: var(--surface-2);
    border: 1px solid var(--border);
    padding: 12px 16px;
    border-radius: 10px;
    font-size: 13px;
    max-width: 380px;
    box-shadow: 0 10px 30px rgba(0,0,0,0.45);
    display: none;
    z-index: 50;
  }
  #toast.ok { border-color: rgba(34,197,94,0.5); color: #86efac; }
  #toast.err { border-color: rgba(239,68,68,0.5); color: #fca5a5; }
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0,0,0,0.7);
    display: none;
    align-items: center;
    justify-content: center;
    z-index: 100;
  }
  .modal-backdrop.open { display: flex; }
  .modal {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 22px;
    width: min(400px, 92vw);
  }
  .modal h3 { margin: 0 0 8px; font-size: 16px; }
  .modal p { margin: 0 0 14px; font-size: 13px; color: var(--muted); }
  .modal input { width: 100%; margin-bottom: 12px; }
  .notice {
    background: var(--warn-dim);
    border: 1px solid rgba(245, 158, 11, 0.35);
    color: #fcd34d;
    border-radius: 8px;
    padding: 10px 14px;
    font-size: 13px;
    margin-bottom: 16px;
    display: none;
  }
</style>
</head>
<body>
<header>
  <div class="brand">
    <div class="logo">F</div>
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
    <button class="tab" data-tab="mods">Mods <span id="mods-tab-count" class="muted"></span></button>
    <button class="tab" data-tab="backups">Backups <span id="backups-tab-count" class="muted"></span></button>
    <button class="tab" data-tab="fabric">Server Setup</button>
  </div>

  <!-- Overview / Console -->
  <section id="panel-overview" class="panel active">
    <div class="stats-grid">
      <div class="stat-card"><div class="label">CPU</div><div class="value" id="stat-cpu">—</div></div>
      <div class="stat-card"><div class="label">Memory</div><div class="value" id="stat-mem">—</div></div>
      <div class="stat-card"><div class="label">RSS</div><div class="value" id="stat-rss">—</div></div>
      <div class="stat-card"><div class="label">Uptime</div><div class="value" id="stat-uptime">—</div></div>
      <div class="stat-card"><div class="label">Mods</div><div class="value" id="stat-mods">—</div></div>
      <div class="stat-card"><div class="label">Backups</div><div class="value" id="stat-backups">—</div></div>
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

  <!-- Mods -->
  <section id="panel-mods" class="panel">
    <div class="card">
      <div class="card-header">
        <h2>Install Fabric Mod</h2>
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
        <span id="loader-hint" class="muted" style="font-size:12px;">Backs up and restarts automatically if the server is running.</span>
      </div>
      <pre id="fabric-output" class="output"></pre>
    </div>

    <div class="card">
      <div class="card-header"><h2>Server Configuration</h2></div>
      <div id="config-grid" class="kv-grid"></div>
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
      if (btn.dataset.tab === "mods") loadMods();
      if (btn.dataset.tab === "backups") loadBackups();
      if (btn.dataset.tab === "fabric") loadFabricVersions();
    });
  });

  function setBusy(busy) {
    ["btn-start", "btn-stop", "btn-restart", "btn-backup"].forEach(id => {
      document.getElementById(id).disabled = busy;
    });
  }

  async function loadStatus() {
    try {
      const data = await api("/api/status");
      serverRunning = data.running;
      const pill = document.getElementById("status-pill");
      pill.className = "pill " + (data.running ? "running" : "stopped");
      pill.innerHTML = `<span class="dot"></span>${data.running ? "RUNNING" : "STOPPED"}`;
      document.getElementById("subtitle").textContent =
        `${(data.serverType || "fabric").toUpperCase()} • ${data.serverEntry || data.config.serverJar}` +
        (data.serverType === "pumpkin" ? " • Native Rust" : ` • ${data.config.minRam}/${data.config.maxRam}`) +
        (data.session ? ` • ${data.session}` : "");

      const p = data.process;
      document.getElementById("stat-cpu").textContent = p ? `${p.cpu}%` : "—";
      document.getElementById("stat-mem").textContent = p ? `${p.mem}%` : "—";
      document.getElementById("stat-rss").textContent = p ? `${Math.round(Number(p.rss) / 1024)} MB` : "—";
      document.getElementById("stat-uptime").textContent = p ? p.elapsed : "—";
      document.getElementById("stat-mods").textContent = `${data.enabledMods}/${data.totalMods}`;
      document.getElementById("stat-backups").textContent = String(data.backupCount);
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
      await loadStatus();
    } catch (err) {
      out.textContent = err.message;
      showToast(err.message, true);
    }
  }

  document.addEventListener("click", e => {
    const btn = e.target.closest("button[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    const name = btn.dataset.name;
    if (action === "toggle-mod") toggleMod(name, btn.dataset.enable === "true");
    if (action === "remove-mod") removeMod(name);
    if (action === "restore-backup") restoreBackup(name);
  });

  async function refreshAll() {
    await Promise.all([loadStatus(), loadLogs()]);
  }

  refreshAll();
  setInterval(() => {
    if (document.getElementById("auto-refresh").checked) {
      loadStatus();
      if (document.getElementById("panel-overview").classList.contains("active")) {
        loadLogs();
      }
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
        if hmac.compare_digest(provided, UI_TOKEN):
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
            info.update(
                {
                    "ok": code == 0,
                    "error": err.strip() if code != 0 else "",
                    "serverType": active_type,
                    "serverEntry": active_entry,
                    "eula": get_eula_status(),
                    "totalMods": len(mods),
                    "enabledMods": sum(1 for m in mods if m["enabled"]),
                    "backupCount": len(backups),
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
            self._send_json(200, info)
            return

        if path == "/api/loaders":
            active_type, active_entry = read_active_server_state()
            self._send_json(
                200,
                {"activeType": active_type, "activeEntry": active_entry, "loaders": SUPPORTED_LOADERS},
            )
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
