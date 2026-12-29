#!/usr/bin/env python3
"""Standalone world ZIP upload page for mc-server-manger (Python standard library)."""
import hmac
import html
import http.server
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parent.parent
MC_DIR = Path(os.environ.get('MC_DIR', '/opt/minecraft/server')).resolve()
HOST = os.environ.get('WORLD_UPLOAD_HOST', '127.0.0.1')
PORT = int(os.environ.get('WORLD_UPLOAD_PORT', '8081'))
TOKEN = os.environ.get('WORLD_UPLOAD_TOKEN', '')
MAX_ZIP = 200 * 1024 * 1024
MAX_UNPACKED = 1024 * 1024 * 1024

PAGE = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Upload Minecraft world</title><style>body{font:16px system-ui;background:#101827;color:#f8fafc;max-width:600px;margin:3rem auto;padding:1rem}form{display:grid;gap:1rem}input,button{font:inherit;padding:.7rem;border-radius:8px}button{background:#22c55e;cursor:pointer}label{display:grid;gap:.3rem}p{line-height:1.6}</style><h1>Upload Minecraft World</h1><p>Stop the Minecraft server first. Upload a ZIP containing level.dat at the root or inside one top-level folder. Existing worlds will never be overwritten. Max ZIP: 200 MiB.</p><form id="f"><label>Access token<input id="token" type="password" required></label><label>New world folder name<input id="name" required pattern="[A-Za-z0-9._+-]+" placeholder="my_world"></label><label>World ZIP<input id="zip" type="file" accept=".zip" required></label><button>Upload World</button></form><p id="result" role="status" aria-live="polite"></p><script>document.getElementById('f').addEventListener('submit',async e=>{e.preventDefault();const f=document.getElementById('zip').files[0],name=document.getElementById('name').value.trim(),out=document.getElementById('result');if(!f||!f.name.toLowerCase().endsWith('.zip')||f.size>200*1024*1024||!name||name==='.'||name==='..'){out.textContent='Invalid name or ZIP';return;}const btn=e.target.querySelector('button');btn.disabled=true;out.textContent='Uploading...';try{const r=await fetch('/upload',{method:'POST',headers:{'X-Upload-Token':document.getElementById('token').value,'X-World-Name':name,'Content-Type':'application/zip'},body:f});const j=await r.json();out.textContent=j.message||j.error||'Unknown result';}catch(err){out.textContent=String(err);}finally{btn.disabled=false;}});</script></html>'''


def server_stopped():
    try:
        p = subprocess.run([str(ROOT / 'scripts/mc-manager.sh'), 'status'], cwd=ROOT,
                           capture_output=True, text=True, timeout=15)
        return p.returncode == 0 and 'RUNNING' not in p.stdout.upper()
    except (OSError, subprocess.TimeoutExpired):
        return False


def unpack_world(raw, name):
    if not re.fullmatch(r'[A-Za-z0-9._+-]+', name) or name in ('.', '..'):
        raise ValueError('Invalid world name')
    target = MC_DIR / name
    if target.exists() or target.is_symlink():
        raise FileExistsError('World already exists')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        files = [i for i in z.infolist() if not i.is_dir()]
        if not files or len(files) > 10000:
            raise ValueError('Empty ZIP or too many files')
        parts = [tuple(i.filename.split('/')) for i in files]
        strip = 1 if all(len(p) > 1 for p in parts) and len({p[0] for p in parts}) == 1 else 0
        selected = []
        total = 0
        for i, p in zip(files, parts):
            if (i.filename.startswith('/') or '\\' in i.filename or
                any(x in ('', '.', '..') for x in p) or
                ((i.external_attr >> 16) & 0o170000) == stat.S_IFLNK):
                raise ValueError('Unsafe ZIP entry')
            rel = p[strip:]
            if not rel:
                raise ValueError('Invalid ZIP layout')
            total += i.file_size
            if total > MAX_UNPACKED:
                raise ValueError('Uncompressed world exceeds 1 GiB')
            selected.append((i, rel))
        if not any(p == ('level.dat',) for _, p in selected):
            raise ValueError('World ZIP must contain level.dat')
        MC_DIR.mkdir(parents=True, exist_ok=True)
        target.mkdir()
        try:
            for info, parts in selected:
                dest = target.joinpath(*parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as source, dest.open('xb') as output:
                    shutil.copyfileobj(source, output, length=1024*1024)
        except Exception:
            shutil.rmtree(target)
            raise
    return name


class Handler(http.server.BaseHTTPRequestHandler):
    def respond(self, code, message):
        data = json.dumps({'message': message} if code == 200 else {'error': message}).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != '/':
            self.send_error(404)
            return
        data = PAGE.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path != '/upload':
            self.send_error(404)
            return
        if not hmac.compare_digest(self.headers.get('X-Upload-Token', ''), TOKEN):
            self.respond(401, 'Invalid token')
            return
        origin = self.headers.get('Origin', '')
        if origin and origin not in ('http://' + self.headers.get('Host', ''), 'https://' + self.headers.get('Host', '')):
            self.respond(403, 'Invalid origin')
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            size = 0
        if not 0 < size <= MAX_ZIP:
            self.respond(413, 'ZIP must be between 1 byte and 200 MiB')
            return
        if not server_stopped():
            self.respond(409, 'Stop Minecraft and verify status before uploading')
            return
        try:
            name = unpack_world(self.rfile.read(size), self.headers.get('X-World-Name', ''))
            self.respond(200, 'Uploaded ' + name + '. Select Use World in the main dashboard.')
        except (ValueError, OSError, zipfile.BadZipFile, RuntimeError) as exc:
            self.respond(400, str(exc))


if __name__ == '__main__':
    if not TOKEN or len(TOKEN) < 20:
        raise SystemExit('Set WORLD_UPLOAD_TOKEN to a strong token (20+ characters)')
    if not 1 <= PORT <= 65535:
        raise SystemExit('Invalid port')
    print(f'World uploader listening at <scrubbed-url-domain>} (LAN only; HTTP is unencrypted)')
    http.server.ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
