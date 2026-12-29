#!/usr/bin/env python3
"""Install a compatible Modrinth server mod with SHA-512 verification.

Required dependencies must be installed separately. No arbitrary download URLs.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://<scrubbed-url-domain>/v2"
IDENT = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
JAR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+()-]*\.jar$")
SHA512 = re.compile(r"^[0-9a-fA-F]{128}$")
MAX_BYTES = 200 * 1024 * 1024
HEADERS = {"User-Agent": "mc-server-manger/experimental (Modrinth integration)"}


def select_version(versions, loader, game_version):
    for version in versions:
        if loader not in version.get("loaders", []) or game_version not in version.get("game_versions", []):
            continue
        if version.get("version_type") != "release":
            continue
        if version.get("environment") in ("client_only", "singleplayer_only"):
            continue
        if any(dep.get("dependency_type") == "required" for dep in version.get("dependencies", [])):
            raise ValueError("This release has required dependencies; install and verify them first")
        files = version.get("files", [])
        for file in sorted(files, key=lambda f: not f.get("primary", False)):
            if JAR.fullmatch(file.get("filename", "")) and SHA512.fullmatch(file.get("hashes", {}).get("sha512", "")):
                url = urllib.parse.urlparse(file.get("url", ""))
                if url.scheme == "https" and url.hostname == "cdn.modrinth.com" and not url.username and not url.password:
                    return file
    raise ValueError("No suitable release JAR found")


def get_versions(project, loader, game_version):
    query = urllib.parse.urlencode({"loaders": json.dumps([loader]), "game_versions": json.dumps([game_version]), "include_changelog": "false"})
    request = urllib.request.Request(f"{API}/project/{project}/version?{query}", headers=HEADERS)
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def install(file, folder):
    folder = Path(folder)
    if folder.is_symlink():
        raise ValueError("Symlinked mods directory not allowed")
    folder.mkdir(parents=True, exist_ok=True)
    folder = folder.resolve(strict=True)
    name = file["filename"]
    dest = folder / name
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Mod already exists; refusing to overwrite")
    request = urllib.request.Request(file["url"], headers=HEADERS)
    fd, temp = tempfile.mkstemp(prefix=".modrinth-", dir=folder)
    try:
        digest = hashlib.sha512()
        with os.fdopen(fd, "wb") as output, urllib.request.urlopen(request, timeout=30) as response:
            # Reject redirects to unexpected hosts.
            final = urllib.parse.urlparse(response.geturl())
            if final.scheme != "https" or final.hostname != "cdn.modrinth.com":
                raise ValueError("Unexpected download redirect")
            total = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    raise ValueError("Mod exceeds 200 MiB limit")
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest().lower() != file["hashes"]["sha512"].lower():
            raise ValueError("SHA-512 mismatch")
        os.link(temp, dest)  # atomic no-overwrite publication
    finally:
        Path(temp).unlink(missing_ok=True)
    return dest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", help="Modrinth project ID or slug")
    parser.add_argument("--loader", required=True, choices=["fabric", "quilt", "forge", "neoforge"])
    parser.add_argument("--game-version", required=True)
    parser.add_argument("--server-dir", default=os.environ.get("MC_DIR", "/opt/minecraft/server"))
    args = parser.parse_args(argv)
    if not IDENT.fullmatch(args.project) or not re.fullmatch(r"[0-9A-Za-z._-]{1,40}", args.game_version):
        parser.error("Invalid project or Minecraft version")
    try:
        file = select_version(get_versions(args.project, args.loader, args.game_version), args.loader, args.game_version)
        path = install(file, Path(args.server_dir) / "mods")
        print(f"Installed {path.name}; restart the server to load it")
        return 0
    except (ValueError, OSError, KeyError, urllib.error.URLError, json.JSONDecodeError) as exc:
        print(f"Modrinth installation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
