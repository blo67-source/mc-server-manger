#!/usr/bin/env python3
"""Read-only file browser confined to a Minecraft server directory."""
import argparse
import os
import sys
from pathlib import Path

MAX_READ = 1024 * 1024


def confined(root: Path, relative: str) -> Path:
    if not relative or relative.startswith("/") or "\\" in relative:
        raise ValueError("Expected a relative path")
    parts = Path(relative).parts
    if any(p in (".", "..") for p in parts):
        raise ValueError("Parent paths are not permitted")
    current = root.resolve(strict=True)
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("Symlinks are not permitted")
    current.relative_to(root.resolve(strict=True))
    return current


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-dir", default=os.environ.get("MC_DIR", "/opt/minecraft/server"))
    parser.add_argument("action", choices=["list", "read"])
    parser.add_argument("path", nargs="?", default=".")
    args = parser.parse_args(argv)
    try:
        root = Path(args.server_dir).resolve(strict=True)
        if args.path == "." and args.action == "list":
            target = root
        else:
            target = confined(root, args.path)
        if args.action == "list":
            if not target.is_dir():
                raise ValueError("Not a directory")
            for item in sorted(target.iterdir()):
                if item.is_symlink() or item.name.startswith("."):
                    continue
                print(("dir  " if item.is_dir() else "file ") + item.name)
        else:
            if not target.is_file() or target.stat().st_size > MAX_READ:
                raise ValueError("Not a readable file under 1 MiB")
            # Prevent accidental disclosure of secrets and private identity files.
            if target.name in (".env", "ops.json", "usercache.json", "whitelist.json", "banned-players.json", "banned-ips.json") or target.suffix.lower() in (".key", ".pem", ".p12", ".jks"):
                raise ValueError("Sensitive file cannot be displayed")
            print(target.read_text(encoding="utf-8"))
        return 0
    except (OSError, ValueError, UnicodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
