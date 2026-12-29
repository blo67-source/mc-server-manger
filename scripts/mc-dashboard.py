#!/usr/bin/env python3
"""Dark fleet dashboard, using the existing account and schedule service."""
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+()-]{0,160}\.jar(?:\.disabled)?')
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,100}')
VERSION = re.compile(r'[0-9A-Za-z._-]{1,40}')
LOADERS = {'fabric', 'quilt', 'forge', 'neoforge'}
MAX_UPLOAD = 24 * 1024 * 1024
SLOTS = threading.BoundedSemaphore(2)
MUTATION = threading.Lock()


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tools = load('mc-fleet-tools-ui')
ui = tools.ui


def literal_settings(path, keys):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError('Invalid server configuration file')
    result = {}
    pattern = re.compile(r'^\s*(?:export\s+)?([A-Z_]+)\s*=(.*)$')
    for line in path.read_text(encoding='utf-8').splitlines():
        match = pattern.fullmatch(line)
        if not match or match[1] not in keys:
            continue
        key, value = match.groups()
        tokens = shlex.split(value, comments=True)
        if key in result or len(tokens) != 1 or any(c in value for c in '$`\\'):
            raise ValueError('Use one literal assignment for ' + key)
        result[key] = tokens[0]
    return result


def target(server, kind):
    if not isinstance(server, str) or not ID.fullmatch(server) or server not in ui.fleet.server_names():
        raise ValueError('Unknown server')
    if kind not in ('mods', 'plugins'):
        raise ValueError('Unknown add-on type')
    config_dir = ui.fleet.CONFIG_DIR
    config = literal_settings(config_dir / (server + '.env'), {'MC_DIR', 'SERVER_TYPE'})
    root = Path(config.get('MC_DIR', ''))
    if not root.is_absolute() or root == Path('/'):
        raise ValueError('Set a literal absolute MC_DIR in the server configuration')
    root = root.resolve(strict=True)
    if not root.is_dir() or root == Path('/'):
        raise ValueError('Invalid server directory')
    if os.environ.get('MC_DIR') and Path(os.environ['MC_DIR']).resolve() != root:
        raise ValueError('Remove the shared MC_DIR environment override')
    state = root / '.mc-server-type'
    loader = literal_settings(state, {'SERVER_TYPE'}).get('SERVER_TYPE') if state.exists() or state.is_symlink() else None
    loader = (loader or config.get('SERVER_TYPE') or '').lower()
    if kind == 'plugins' and loader not in {'paper', 'purpur', 'folia'}:
        raise ValueError('Plugins require Paper, Purpur or Folia')
    if kind == 'mods' and loader not in LOADERS:
        raise ValueError('Mods require Fabric, Quilt, Forge or NeoForge')
    folder = root / kind
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise ValueError('Invalid add-on directory')
    return root, folder, loader


def require_name(value, active_only=False):
    if not isinstance(value, str) or not NAME.fullmatch(value) or (active_only and not value.endswith('.jar')):
        raise ValueError('Use a valid JAR filename')
    return value


def packages(folder):
    if not folder.exists():
        return []
    items = []
    for item in sorted(folder.iterdir()):
        if NAME.fullmatch(item.name) and not item.is_symlink() and item.is_file():
            items.append({'name': item.name, 'enabled': not item.name.endswith('.disabled'), 'size': item.stat().st_size})
            if len(items) == 500:
                break
    return items


def change_file(folder, action, name):
    source = folder / require_name(name)
    if source.is_symlink() or not source.is_file():
        raise ValueError('Add-on not found')
    if action == 'remove':
        source.unlink()
        return
    if action == 'enable' and source.name.endswith('.disabled'):
        dest = folder / source.name[:-9]
    elif action == 'disable' and source.name.endswith('.jar'):
        dest = folder / (source.name + '.disabled')
    else:
        raise ValueError('Add-on is already in that state')
    os.link(source, dest, follow_symlinks=False)
    try:
        source.unlink()
    except OSError:
        dest.unlink()
        raise


def validate_archive(path, kind):
    with zipfile.ZipFile(path) as archive:
        files = archive.infolist()
        if len(files) > 8192 or sum(item.file_size for item in files) > 192 * 1024 * 1024:
            raise ValueError('JAR contents exceed the inspection limit')
        expected = {'plugin.yml', 'paper-plugin.yml'} if kind == 'plugins' else {'fabric.mod.json', 'quilt.mod.json', 'META-INF/mods.toml', 'META-INF/neoforge.mods.toml'}
        if not any(not item.is_dir() and item.filename in expected and 0 < item.file_size <= 1024 * 1024 for item in files):
            raise ValueError('JAR is missing its add-on descriptor')
        if archive.testzip() is not None:
            raise ValueError('JAR integrity check failed')


def receive(stream, size, folder, kind, name):
    if not 0 < size <= MAX_UPLOAD:
        raise ValueError('Upload must be between 1 byte and 24 MiB')
    require_name(name, active_only=True)
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.upload-', dir=folder) as temp:
        path = Path(temp) / name
        with path.open('wb') as out:
            while size:
                chunk = stream.read(min(size, 65536))
                if not chunk:
                    raise ValueError('Incomplete upload')
                out.write(chunk)
                size -= len(chunk)
        validate_archive(path, kind)
        os.link(path, folder / name, follow_symlinks=False)


def modrinth_worker(argv):
    from urllib.request import HTTPRedirectHandler, build_opener, install_opener, ProxyHandler
    class OfficialOnly(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            source, dest = urlsplit(req.full_url), urlsplit(newurl)
            if dest.scheme != 'https' or source.netloc != dest.netloc or dest.netloc not in {'api.modrinth.com', 'cdn.modrinth.com'}:
                raise ValueError('Unexpected redirect from Modrinth')
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    install_opener(build_opener(ProxyHandler({}), OfficialOnly()))
    modrinth = load('mc-modrinth')
    return modrinth.main(argv)


def require_stopped(server):
    _, status = ui.run_action(server, 'status')
    if status.strip() != 'STOPPED':
        raise ValueError('Stop the server before changing add-ons')


class Handler(tools.Handler):
    def do_GET(self):
        asset = {'/dashboard.css': ('fleet-console.css', 'text/css'), '/dashboard.js': ('fleet-console.js', 'text/javascript')}.get(self.path)
        if asset:
            return self.send(200, (HERE / asset[0]).read_text(encoding='utf-8'), asset[1])
        return super().do_GET()

    def do_POST(self):
        if self.path not in ('/api/addons', '/api/addons/upload'):
            return super().do_POST()
        if self.headers.get('Origin') != ui.ORIGIN:
            return self.reply(403, {'error': 'Origin rejected'})
        data = self.database()
        if data is None:
            return
        user = self.identity(data)
        if user is None:
            return self.reply(401, {'error': 'Sign in first'})
        if not SLOTS.acquire(blocking=False):
            return self.reply(429, {'error': 'Add-on tools are busy'})
        try:
            return self.handle_addons(data, user)
        except (ValueError, zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
            return self.reply(400, {'error': str(exc) or 'Invalid add-on request'})
        except FileExistsError:
            return self.reply(409, {'error': 'The destination file already exists'})
        except (OSError, subprocess.TimeoutExpired):
            return self.reply(503, {'error': 'Add-on operation unavailable; check the local service logs'})
        finally:
            SLOTS.release()

    def handle_addons(self, data, user):
        length = int(self.headers.get('Content-Length', '0'))
        upload = self.path.endswith('/upload')
        if upload:
            if self.headers.get_content_type() != 'application/octet-stream' or not 0 < length <= MAX_UPLOAD:
                raise ValueError('Expected a JAR upload no larger than 24 MiB')
            server, kind = self.headers.get('X-Fleet-Server'), self.headers.get('X-Addon-Kind')
            name, action = self.headers.get('X-Addon-Name'), 'upload'
            payload = {}
        else:
            if not 0 < length <= 2048 or self.headers.get_content_type() != 'application/json':
                raise ValueError('Invalid request size or type')
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError('Expected a JSON object')
            server, kind, action, name = (payload.get(k) for k in ('server', 'kind', 'action', 'name'))
        if kind not in ('mods', 'plugins') or not ui.accounts.allowed(data, user, kind):
            return self.reply(403, {'error': 'Add-on management requires an administrator'})
        root, folder, loader = target(server, kind)
        if action == 'list':
            return self.reply(200, {'items': packages(folder), 'loader': loader})
        if action not in ('upload', 'enable', 'disable', 'remove', 'modrinth') or (action == 'upload' and not upload):
            raise ValueError('Unknown add-on action')
        with MUTATION:
            require_stopped(server)
            if upload:
                receive(self.rfile, length, folder, kind, name)
            elif action == 'modrinth' and kind == 'mods':
                version = payload.get('version')
                if not isinstance(name, str) or not ID.fullmatch(name) or not isinstance(version, str) or not VERSION.fullmatch(version):
                    raise ValueError('Enter a Modrinth project ID or slug and your Minecraft version')
                result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--modrinth-worker', '--loader', loader, '--game-version', version, '--server-dir', str(root), '--', name], capture_output=True, text=True, errors='replace', timeout=100)
                if result.returncode:
                    return self.reply(502, {'error': result.stderr.strip()[-600:] or 'Modrinth installation failed'})
            elif action in ('enable', 'disable', 'remove'):
                change_file(folder, action, name)
            else:
                raise ValueError('Unknown add-on action')
        print(json.dumps({'event': 'fleet_addon', 'user': user, 'server': server, 'kind': kind, 'action': action}), flush=True)
        self.reply(200, {'message': 'Saved. Start the server to load its enabled add-ons.'})


def main():
    ui.HTML = ui.HTML.replace('<title>', '<link rel="stylesheet" href="/dashboard.css"><script defer src="/dashboard.js"></script><title>', 1)
    tools.Handler = Handler
    tools.main()


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--modrinth-worker':
        raise SystemExit(modrinth_worker(sys.argv[2:]))
    main()
