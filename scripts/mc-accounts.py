#!/usr/bin/env python3
"""Local account and role store (CLI only; not yet wired to web authentication)."""
import argparse
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path

ROLES = {"viewer": {"status", "logs"}, "operator": {"status", "logs", "start", "stop", "restart", "backup"}, "admin": {"status", "logs", "start", "stop", "restart", "backup", "players", "mods", "plugins", "settings", "accounts"}}
USERNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{2,31}$")
ITERATIONS = 200000


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS).hex()


def load(path):
    if path.is_symlink():
        raise ValueError("Symlinked account database is forbidden")
    if not path.exists():
        return {}
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError("Account database permissions must be 0600")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid account database")
    return data


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Symlinked account database is forbidden")
    fd, name = tempfile.mkstemp(prefix=".accounts-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def add(data, username, role, password):
    if not USERNAME.fullmatch(username) or role not in ROLES:
        raise ValueError("Invalid username or role")
    if username in data:
        raise ValueError("Account already exists")
    if len(password) < 12 or len(password) > 1024:
        raise ValueError("Password must be 12-1024 characters")
    salt = secrets.token_hex(16)
    data[username] = {"role": role, "salt": salt, "hash": derive(password, salt)}


def authenticate(data, username, password):
    record = data.get(username)
    if not isinstance(record, dict):
        return False
    try:
        actual = derive(password, record["salt"])
        return hmac.compare_digest(actual, record["hash"])
    except (KeyError, ValueError, TypeError):
        return False


def allowed(data, username, permission):
    record = data.get(username, {})
    return isinstance(record, dict) and permission in ROLES.get(record.get("role"), set())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=os.environ.get("MC_ACCOUNTS_DB", str(Path.home() / ".config/mc-server-manger/accounts.json")))
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("add")
    p.add_argument("username")
    p.add_argument("role", choices=sorted(ROLES))
    p = sub.add_parser("remove")
    p.add_argument("username")
    sub.add_parser("list")
    p = sub.add_parser("check")
    p.add_argument("username")
    p.add_argument("permission")
    args = parser.parse_args(argv)
    try:
        path = Path(args.db).expanduser()
        data = load(path)
        if args.action == "add":
            password = getpass.getpass("New password (12+ characters): ")
            confirm = getpass.getpass("Confirm password: ")
            if password != confirm:
                raise ValueError("Passwords do not match")
            add(data, args.username, args.role, password)
            save(path, data)
            print("Account added")
        elif args.action == "remove":
            if args.username not in data:
                raise ValueError("Unknown account")
            del data[args.username]
            save(path, data)
            print("Account removed")
        elif args.action == "list":
            for name, record in sorted(data.items()):
                print(name, record.get("role", "unknown"))
        else:
            print("allowed" if allowed(data, args.username, args.permission) else "denied")
            return 0 if allowed(data, args.username, args.permission) else 1
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
