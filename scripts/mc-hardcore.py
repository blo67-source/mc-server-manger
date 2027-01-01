#!/usr/bin/env python3
"""Set up a fresh Minecraft Java Edition Hardcore world on a stopped server."""

import argparse
import os
from pathlib import Path
import re
import stat
import tempfile

WORLD_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
SETTING = re.compile(rb'^[ \t\f]*(?:hardcore|level-name)(?=[ \t\f:=]|$)')


def configure(server_dir, world):
    if not WORLD_NAME.fullmatch(world):
        raise ValueError('Use 1 to 64 letters, digits, underscores or hyphens, starting with a letter or digit.')
    if not server_dir.is_dir():
        raise ValueError('Server directory does not exist.')
    if any(os.path.lexists(server_dir / (world + suffix)) for suffix in ('', '_nether', '_the_end')):
        raise ValueError('A world or companion dimension folder already exists. Pick a new world name.')

    properties = server_dir / 'server.properties'
    metadata = properties.lstat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError('server.properties must be a regular file, not a symlink.')
    raw = properties.read_bytes()
    lines = re.split(rb'\r\n|\n|\r', raw)
    if any(line.endswith(b'\\') or b'\\' in re.split(rb'[ \t\f:=]', line.lstrip(b' \t\f'), maxsplit=1)[0]
           for line in lines if not line.lstrip(b' \t\f').startswith((b'#', b'!'))):
        raise ValueError('Escaped property keys or continued lines are not supported; no changes made.')
    newline = b'\r\n' if b'\r\n' in raw else b'\n'
    kept = [line for line in lines if not SETTING.match(line)]
    if kept and not kept[-1]:
        kept.pop()
    updated = newline.join(kept + [b'level-name=' + world.encode('ascii'), b'hardcore=true', b''])

    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=server_dir, prefix='.server.properties.', delete=False) as handle:
            temp_path = Path(handle.name)
            temp_metadata = os.fstat(handle.fileno())
            if (temp_metadata.st_uid, temp_metadata.st_gid) != (metadata.st_uid, metadata.st_gid):
                os.fchown(handle.fileno(), metadata.st_uid, metadata.st_gid)
            os.fchmod(handle.fileno(), stat.S_IMODE(metadata.st_mode) & 0o777)
            handle.write(updated)
        os.replace(temp_path, properties)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server-dir', required=True, type=Path, help='Java server directory containing server.properties')
    parser.add_argument('--server-stopped', action='store_true', required=True,
                        help='Acknowledge the server is stopped; this script does not check or stop it')
    parser.add_argument('world', help='Name for a new world folder')
    args = parser.parse_args()
    try:
        configure(args.server_dir, args.world)
    except (OSError, ValueError) as error:
        parser.exit(1, f'Hardcore setup failed: {error}\n')
    print(f'Hardcore configured for new world {args.world}. Start the server to generate it.')


if __name__ == '__main__':
    main()
