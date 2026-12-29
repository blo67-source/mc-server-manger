#!/usr/bin/env python3
"""Experimental mobile-friendly fleet dashboard. Python standard library only."""
import hmac
import http.server
import json
import os
import re
import subprocess
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLEET = ROOT / "scripts" / "mc-fleet.sh"
CONFIG_DIR = Path(os.environ.get("MC_FLEET_CONFIG_DIR", str(ROOT / "servers")))
HOST = os.environ.get("FLEET_UI_HOST", "127.0.0.1")
PORT = int(os.environ.get("FLEET_UI_PORT", "8090"))
TOKEN = os.environ.get("FLEET_UI_TOKEN", "")
IDENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
ACTIONS = {"start", "stop", "restart"}
HTML = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#123c2a"><link rel="manifest" href="/manifest.webmanifest"><title>MC Fleet</title><style>body{font:16px system-ui;background:#101b18;color:#f3faf6;margin:0}main{max-width:780px;margin:auto;padding:20px}header{background:#123c2a;padding:18px}h1{margin:0;font-size:24px}.card{background:#1c3029;padding:18px;border-radius:14px;margin:14px 0}button,input{padding:11px;border-radius:8px;font:inherit}button{background:#3bd68a;border:0;color:#062516;margin:5px;cursor:pointer}button:focus-visible,input:focus-visible{outline:3px solid #fff}input{max-width:100%;box-sizing:border-box}pre{white-space:pre-wrap;overflow-wrap:anywhere}small{color:#b6d2c3}#cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:12px}</style></head><body><header><h1>MC Fleet</h1><small>Local server management</small></header><main><label for="token">Access token</label><br><input id="token" type="password" autocomplete="off" placeholder="FLEET_UI_TOKEN"><button id="refresh">Refresh</button><p id="message" role="status" aria-live="polite"></p><div id="cards"></div><small>Online access required for server actions. No credentials or API responses are cached.</small></main><script>const $=id=>document.getElementById(id);let token='';$('refresh').addEventListener('click',()=>{token=$('token').value;load()});async function request(path,options={}){const r=await fetch(path,{...options,headers:{'X-Fleet-Token':token,...options.headers},cache:'no-store'});const data=await r.json();if(!r.ok)throw Error(data.error||'Request failed');return data}async function load(){$('message').textContent='Loading...';$('cards').replaceChildren();try{const data=await request('/api/servers');for(const s of data.servers){const card=document.createElement('section');card.className='card';const title=document.createElement('h2');title.textContent=s.name;const status=document.createElement('pre');status.textContent=s.status;card.append(title,status);for(const action of ['start','stop','restart']){const b=document.createElement('button');b.textContent=action;b.addEventListener('click',async()=>{if(action!=='start'&&!confirm(action+' '+s.name+'?'))return;b.disabled=true;try{const result=await request('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({server:s.name,action})});$('message').textContent=result.output;await load()}catch(e){$('message').textContent=e.message}finally{b.disabled=false}});card.append(b)}$('cards').append(card)}$('message').textContent=data.servers.length+' configured servers'}catch(e){$('message').textContent=e.message}}if('serviceWorker'in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});</script></body></html>'''
SW = "const CACHE='mc-fleet-shell-v1';self.addEventListener('install',e=>e.waitUntil(caches.open(CACHE).then(c=>c.addAll(['/','/manifest.webmanifest']))));self.addEventListener('fetch',e=>{const u=new URL(e.request.url);if(e.request.method!=='GET'||u.pathname.startsWith('/api/'))return;if(u.origin===self.location.origin)e.respondWith(fetch(e.request).catch(()=>caches.match(e.request)))});"
MANIFEST = {"name":"Minecraft Fleet Manager","short_name":"MC Fleet","start_url":"/","scope":"/","display":"standalone","background_color":"#101b18","theme_color":"#123c2a","icons":[{"src":"/icon.svg","sizes":"any","type":"image/svg+xml","purpose":"any maskable"}]}
ICON = '<svg xmlns="http://<scrubbed-url-domain>/2000/svg" viewBox="0 0 192 192"><rect width="192" height="192" rx="36" fill="#123c2a"/><text x="96" y="119" text-anchor="middle" font-family="sans-serif" font-size="64" font-weight="bold" fill="#3bd68a">MC</text></svg>'


def server_names():
    if not CONFIG_DIR.is_dir():
        return []
    return sorted(p.stem for p in CONFIG_DIR.glob("*.env") if p.is_file() and not p.is_symlink() and IDENT.fullmatch(p.stem))


def run(server, action):
    if server not in server_names() or action not in ACTIONS | {"status"}:
        raise ValueError("Unknown server or action")
    env = os.environ.copy()
    env["MC_FLEET_CONFIG_DIR"] = str(CONFIG_DIR)
    env.pop("FLEET_UI_TOKEN", None)
    try:
        result = subprocess.run(["bash", str(FLEET), server, action], env=env, capture_output=True, text=True, timeout=180)
        return result.returncode, (result.stdout + result.stderr)[-4096:]
    except subprocess.TimeoutExpired:
        return 124, "Command timed out"


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, content, mime="application/json"):
        body = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if mime == "application/json" else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'")
        self.end_headers()
        self.wfile.write(body)

    def authorised(self):
        if TOKEN and hmac.compare_digest(self.headers.get("X-Fleet-Token", ""), TOKEN):
            return True
        self.send(401, json.dumps({"error":"Invalid token"}))
        return False

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        static = {"/":(HTML,"text/html; charset=utf-8"),"/manifest.webmanifest":(json.dumps(MANIFEST),"application/manifest+json"),"/sw.js":(SW,"text/javascript"),"/icon.svg":(ICON,"image/svg+xml")}
        if path in static:
            content, mime = static[path]
            self.send(200, content, mime)
        elif path == "/api/servers" and self.authorised():
            servers = [{"name":name,"status":run(name,"status")[1]} for name in server_names()]
            self.send(200, json.dumps({"servers":servers}))
        else:
            self.send(404, json.dumps({"error":"Not found"}))

    def do_POST(self):
        if self.path != "/api/action":
            self.send(404, json.dumps({"error":"Not found"}))
            return
        if not self.authorised():
            return
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
            self.send(403, json.dumps({"error":"Origin rejected"}))
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 2048:
                raise ValueError("Invalid request size")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object")
            code, output = run(data.get("server"), data.get("action"))
            self.send(200 if code == 0 else 400, json.dumps({"ok":code==0,"output":output}))
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.send(400, json.dumps({"error":str(exc)}))


def main():
    if not TOKEN or len(TOKEN) < 20:
        raise SystemExit("Set FLEET_UI_TOKEN to a strong token of at least 20 characters")
    if HOST not in ("127.0.0.1", "::1", "localhost"):
        raise SystemExit("Bind locally and use an HTTPS reverse proxy for remote access")
    http.server.ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
