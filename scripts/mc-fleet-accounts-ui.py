#!/usr/bin/env python3
"""Account-based fleet dashboard with local server controls and backups."""
import hashlib
import hmac
import http.server
import importlib.util
import json
import os
import re
import secrets
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit


def load_sibling(name):
    path = Path(__file__).with_name(name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


accounts = load_sibling('mc-accounts')
fleet = load_sibling('mc-fleet-ui')
DB = Path(os.environ.get('MC_ACCOUNTS_DB', '~/.config/mc-server-manger/accounts.json')).expanduser()
ORIGIN = os.environ.get('FLEET_UI_ORIGIN', 'http://<scrubbed-url-domain>')
COOKIE = 'mc_fleet_session'
ACTIONS = ('start', 'stop', 'restart', 'backup')
SESSION_SECONDS = 3600
LOCK = threading.Lock()
SESSIONS = {}
ATTEMPTS = deque()
AUTH_SLOTS = threading.BoundedSemaphore(4)
DUMMY = {'salt': secrets.token_hex(16), 'hash': '0' * 64}

HTML = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="manifest" href="/manifest.webmanifest"><title>MC Fleet accounts</title><style>body{font:16px system-ui;max-width:48rem;margin:auto;padding:1rem;color-scheme:light dark}form,section{border:1px solid gray;padding:1rem;margin:1rem 0;border-radius:.6rem}label{display:block;margin:.5rem 0}input,button{font:inherit;padding:.5rem;margin:.2rem;max-width:95%}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><h1>MC Fleet</h1><form id="login"><label>Username <input id="user" autocomplete="username" required maxlength="32"></label><label>Password <input id="pass" type="password" autocomplete="current-password" required maxlength="1024"></label><button>Sign in</button></form><button id="refresh" type="button" hidden>Refresh</button><button id="logout" type="button" hidden>Sign out</button><p id="message" role="status"></p><div id="servers"></div><script>
const el=id=>document.getElementById(id);
async function call(path,body){const opts=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)};const r=await fetch(path,{...opts,cache:'no-store'});const d=await r.json();if(!r.ok){if(r.status===401) signedOut();throw Error(d.error||'Request failed');}return d;}
function signedOut(){el('login').hidden=false;el('refresh').hidden=true;el('logout').hidden=true;el('servers').replaceChildren();}
async function refresh(){const d=await call('/api/servers');el('login').hidden=true;el('refresh').hidden=false;el('logout').hidden=false;el('servers').replaceChildren();for(const s of d.servers){const card=document.createElement('section');const h=document.createElement('h2');h.textContent=s.name;const p=document.createElement('pre');p.textContent=s.status;card.append(h,p);for(const action of d.actions){const b=document.createElement('button');b.type='button';b.textContent=action;b.onclick=async()=>{if(['stop','restart'].includes(action)&&!confirm(action+' '+s.name+'?'))return;b.disabled=true;try{const result=await call('/api/action',{server:s.name,action});await refresh();el('message').textContent=result.output||'Done';}catch(e){el('message').textContent=e.message;}finally{b.disabled=false;}};card.append(b);}el('servers').append(card);}el('message').textContent=d.servers.length+' configured servers';}
function show(e){el('message').textContent=e.message;}
el('login').onsubmit=async e=>{e.preventDefault();const password=el('pass').value;el('pass').value='';try{await call('/api/login',{username:el('user').value,password});await refresh();}catch(e){show(e);}};
el('refresh').onclick=()=>refresh().catch(show);
el('logout').onclick=async()=>{try{await call('/api/logout',{});signedOut();el('message').textContent='Signed out';}catch(e){show(e);}};
refresh().catch(show);if('serviceWorker'in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
</script></html>'''
SW = "const K='mc-fleet-accounts-v1';self.addEventListener('install',e=>e.waitUntil(caches.open(K).then(c=>c.add('/offline'))));self.addEventListener('fetch',e=>{if(e.request.mode==='navigate'&&new URL(e.request.url).pathname==='/')e.respondWith(fetch(e.request).catch(()=>caches.match('/offline')));});"


def run_action(server, action):
    if action != 'backup':
        return fleet.run(server, action)
    env = os.environ.copy()
    env['MC_FLEET_CONFIG_DIR'] = str(fleet.CONFIG_DIR)
    env.pop('FLEET_UI_TOKEN', None)
    try:
        result = subprocess.run(['bash', str(fleet.FLEET), server, 'backup'], env=env,
                                capture_output=True, text=True, errors='replace', timeout=300)
        return result.returncode, (result.stdout + result.stderr)[-4096:]
    except subprocess.TimeoutExpired:
        return 124, 'Backup command timed out'


class Handler(fleet.Handler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def reply(self, code, data, cookie=None):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Length', str(len(body)))
        if cookie is not None:
            value = f'{COOKIE}={cookie}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_SECONDS if cookie else 0}'
            if ORIGIN.startswith('https://'):
                value += '; Secure'
            self.send_header('Set-Cookie', value)
        self.end_headers()
        self.wfile.write(body)

    def session_key(self):
        for field in self.headers.get('Cookie', '').split(';'):
            name, _, value = field.strip().partition('=')
            if name == COOKIE and re.fullmatch(r'[A-Za-z0-9_-]{43}', value):
                return hashlib.sha256(value.encode()).digest()
        return None

    def identity(self, data):
        with LOCK:
            session = SESSIONS.get(self.session_key())
        if session is None or session[2] <= time.monotonic():
            return None
        username, password_hash, _ = session
        record = data.get(username)
        if not isinstance(record, dict) or record.get('hash') != password_hash:
            return None
        return username

    def database(self):
        try:
            return accounts.load(DB)
        except (ValueError, OSError):
            self.reply(503, {'error': 'Account store unavailable'})
            return None

    def do_GET(self):
        path = urlsplit(self.path).path
        static = {'/': (HTML, 'text/html; charset=utf-8'),
                  '/manifest.webmanifest': (json.dumps(fleet.MANIFEST), 'application/manifest+json'),
                  '/sw.js': (SW, 'text/javascript'), '/icon.svg': (fleet.ICON, 'image/svg+xml'),
                  '/offline': ('<!doctype html><meta charset=utf-8><title>Offline</title><h1>MC Fleet is offline</h1><p>Reconnect and reload to manage servers.</p>', 'text/html; charset=utf-8')}
        if path in static:
            self.send(200, *static[path])
            return
        if path != '/api/servers':
            self.reply(404, {'error': 'Not found'})
            return
        data = self.database()
        if data is None:
            return
        username = self.identity(data)
        if username is None:
            self.reply(401, {'error': 'Sign in to manage servers'})
            return
        if not accounts.allowed(data, username, 'status'):
            self.reply(403, {'error': 'Permission denied'})
            return
        servers = []
        for name in fleet.server_names():
            try:
                _, status = run_action(name, 'status')
            except (ValueError, OSError):
                status = 'Status unavailable'
            servers.append({'name': name, 'status': status})
        self.reply(200, {'servers': servers, 'actions': [action for action in ACTIONS if accounts.allowed(data, username, action)]})

    def do_POST(self):
        if self.path not in ('/api/login', '/api/logout', '/api/action'):
            self.reply(404, {'error': 'Not found'})
            return
        if self.headers.get('Origin') != ORIGIN:
            self.reply(403, {'error': 'Origin rejected'})
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 8192 or self.headers.get_content_type() != 'application/json':
                raise ValueError
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, TimeoutError):
            self.reply(400, {'error': 'Invalid request'})
            return
        if self.path == '/api/logout':
            with LOCK:
                SESSIONS.pop(self.session_key(), None)
            self.reply(200, {'ok': True}, '')
            return
        data = self.database()
        if data is None:
            return
        if self.path == '/api/login':
            self.login(data, payload)
            return
        username = self.identity(data)
        if username is None:
            self.reply(401, {'error': 'Sign in to manage servers'})
            return
        action, server = payload.get('action'), payload.get('server')
        if not isinstance(action, str) or action not in ACTIONS or not isinstance(server, str) or server not in fleet.server_names():
            self.reply(400, {'error': 'Unknown server or action'})
            return
        if not accounts.allowed(data, username, action):
            self.reply(403, {'error': 'Permission denied'})
            return
        try:
            code, output = run_action(server, action)
        except (ValueError, OSError):
            code, output = 1, 'Server action unavailable'
        print(json.dumps({'event': 'fleet_action', 'user': username, 'server': server, 'action': action, 'exit': code}), flush=True)
        self.reply(200 if code == 0 else 502, {'output' if code == 0 else 'error': output or 'Command failed'})

    def login(self, data, payload):
        username, password = payload.get('username'), payload.get('password')
        if not isinstance(username, str) or not accounts.USERNAME.fullmatch(username) or not isinstance(password, str) or not 1 <= len(password) <= 1024:
            self.reply(400, {'error': 'Invalid credentials format'})
            return
        now = time.monotonic()
        with LOCK:
            while ATTEMPTS and ATTEMPTS[0] <= now - 60:
                ATTEMPTS.popleft()
            limited = len(ATTEMPTS) >= 30
            if not limited:
                ATTEMPTS.append(now)
        if limited or not AUTH_SLOTS.acquire(blocking=False):
            self.reply(429, {'error': 'Too many login attempts'})
            return
        try:
            record = data.get(username)
            entry = record if isinstance(record, dict) else DUMMY
            valid = accounts.authenticate({username: entry}, username, password)
        finally:
            AUTH_SLOTS.release()
        if not valid or not isinstance(record, dict) or not accounts.allowed(data, username, 'status'):
            self.reply(401, {'error': 'Invalid username or password'})
            return
        token = secrets.token_urlsafe(32)
        with LOCK:
            for key in list(SESSIONS):
                if SESSIONS[key][2] <= now:
                    del SESSIONS[key]
            SESSIONS.pop(self.session_key(), None)
            if len(SESSIONS) >= 256:
                SESSIONS.pop(next(iter(SESSIONS)))
            SESSIONS[hashlib.sha256(token.encode()).digest()] = (username, record['hash'], now + SESSION_SECONDS)
        self.reply(200, {'ok': True}, token)


def main():
    url = urlsplit(ORIGIN)
    if (url.scheme != 'https' and ORIGIN != f'<scrubbed-url-domain>}') or not url.hostname or url.path or url.query or url.fragment or url.username is not None:
        raise SystemExit('Set FLEET_UI_ORIGIN to the exact HTTPS origin, or the local loopback URL.')
    try:
        data = accounts.load(DB)
    except (ValueError, OSError) as exc:
        raise SystemExit(f'Cannot load account database: {exc}') from exc
    if not any(accounts.allowed(data, user, 'accounts') for user in data):
        raise SystemExit('Create a local admin with mc-accounts.py before starting the dashboard.')
    with http.server.ThreadingHTTPServer(('127.0.0.1', fleet.PORT), Handler) as server:
        print(f'MC Fleet account UI: {ORIGIN}', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
