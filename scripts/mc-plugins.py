#!/usr/bin/env python3
"""Manage local plugin JARs for Bukkit-compatible servers; no remote downloads."""
import argparse
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

VALID_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*\.jar(?:\.disabled)?$")
SUPPORTED = {"paper", "purpur", "folia"}


def plugin_dir(server: Path) -> Path:
    state = server / ".mc-server-type"
    kind = os.environ.get("SERVER_TYPE", "fabric").lower()
    if state.is_file():
        for line in state.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("SERVER_TYPE="):
                kind = line.split("=", 1)[1].strip().lower()
    if kind not in SUPPORTED:
        raise ValueError(f"Plugin management requires Paper, Purpur or Folia (found {kind})")
    root = server.resolve(strict=True)
    target = root / "plugins"
    if target.is_symlink():
        raise ValueError("Symlinked plugin directories are not allowed")
    target.mkdir(exist_ok=True)
    return target


def checked_file(folder: Path, name: str) -> Path:
    if not VALID_NAME.fullmatch(name) or name in (".", ".."):
        raise ValueError("Invalid plugin filename")
    target = folder / name
    if target.is_symlink():
        raise ValueError("Symlinked plugins are not allowed")
    return target


def valid_jar(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            return archive.testzip() is None and any(
                name in archive.namelist() for name in ("plugin.yml", "paper-plugin.yml")
            )
    except (OSError, zipfile.BadZipFile):
        return False


def install(folder: Path, source: Path) -> None:
    if source.is_symlink() or not source.is_file() or not VALID_NAME.fullmatch(source.name) or not source.name.endswith(".jar"):
        raise ValueError("Source must be a regular .jar file with a safe name")
    if source.stat().st_size > 200 * 1024 * 1024 or not valid_jar(source):
        raise ValueError("Invalid plugin JAR, missing descriptor, or file too large")
    dest = checked_file(folder, source.name)
    if dest.exists():
        raise FileExistsError("Plugin already exists")
    fd, tmp = tempfile.mkstemp(prefix=".plugin-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as out, source.open("rb") as inp:
            shutil.copyfileobj(inp, out)
        if not valid_jar(Path(tmp)):
            raise ValueError("Plugin validation failed after copy")
        os.link(tmp, dest)  # never overwrite an existing plugin
    finally:
        Path(tmp).unlink(missing_ok=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-dir", default=os.environ.get("MC_DIR", "/opt/minecraft/server"))
    parser.add_argument("action", choices=["list", "install", "enable", "disable", "remove"])
    parser.add_argument("argument", nargs="?")
    args = parser.parse_args(argv)
    try:
        folder = plugin_dir(Path(args.server_dir))
        if args.action == "list":
            if args.argument:
                raise ValueError("list takes no argument")
            for item in sorted(folder.iterdir()):
                if VALID_NAME.fullmatch(item.name) and item.is_file() and not item.is_symlink():
                    print(item.name)
        else:
            if not args.argument:
                raise ValueError("Missing plugin filename or source path")
            if args.action == "install":
                install(folder, Path(args.argument))
            elif args.action in ("enable", "disable"):
                name = args.argument
                if args.action == "enable" and not name.endswith(".jar.disabled"):
                    raise ValueError("Enable expects .jar.disabled")
                if args.action == "disable" and not name.endswith(".jar"):
                    raise ValueError("Disable expects .jar")
                source = checked_file(folder, name)
                dest_name = name[:-9] if args.action == "enable" else name + ".disabled"
                dest = checked_file(folder, dest_name)
                if not source.is_file() or dest.exists():
                    raise ValueError("Plugin missing or target exists")
                source.rename(dest)
            else:
                target = checked_file(folder, args.argument)
                if not target.is_file():
                    raise ValueError("Plugin not found")
                target.unlink()
        return 0
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
