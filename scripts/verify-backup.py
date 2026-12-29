#!/usr/bin/env python3
"""Validate a Minecraft backup archive before manually restoring it.

Usage: python3 scripts/verify-backup.py /path/to/backup.tar.gz
This command does not extract or modify the backup.
"""
import argparse
import pathlib
import sys
import tarfile


def verify(path: pathlib.Path) -> None:
    if not path.is_file():
        raise ValueError("backup file does not exist")
    if not path.name.endswith(".tar.gz"):
        raise ValueError("expected a .tar.gz archive")
    try:
        with tarfile.open(path, "r:gz") as archive:
            for member in archive:
                name = pathlib.PurePosixPath(member.name)
                if name.is_absolute() or ".." in name.parts:
                    raise ValueError(f"unsafe archive path: {member.name}")
                if not (member.isfile() or member.isdir()):
                    raise ValueError(f"unsupported archive entry: {member.name}")
                if member.isfile():
                    stream = archive.extractfile(member)
                    if stream is None:
                        raise ValueError(f"unreadable archive entry: {member.name}")
                    with stream:
                        while stream.read(1024 * 1024):
                            pass
    except (OSError, EOFError, tarfile.TarError) as exc:
        raise ValueError(f"corrupt or unreadable backup: {exc}") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=pathlib.Path)
    args = parser.parse_args()
    try:
        verify(args.archive)
    except ValueError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    print(f"VALID: {args.archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
