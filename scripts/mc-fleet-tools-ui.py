#!/usr/bin/env python3
"""Run the account dashboard with daily backup and player controls enabled."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('fleet_account_ui', HERE / 'mc-fleet-accounts-ui.py')
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
# Derive the local default from the actual port, including a custom port.
ui.ORIGIN = os.environ.get('FLEET_UI_ORIGIN', f'<scrubbed-url-domain>}')
SCHEDULES = ui.DB.with_name('fleet-backup-schedules.json')
LOCK = threading.Lock()
PLAYER_SLOTS = threading.BoundedSemaphore(4)
CLOCK = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')
PLAYER = re.compile(r'[A-Za-z0-9_]{3,16}')
COMMANDS = {'allow': ('whitelist', 'add'), 'unallow': ('whitelist', 'remove'),
            'op': ('op',), 'deop': ('deop',), 'kick': ('kick',),
            'whitelist-on': ('whitelist', 'on'), 'whitelist-off': ('whitelist', 'off'),
            'whitelist-list': ('whitelist', 'list'), 'players': ('list',)}
NEEDS_PLAYER = {'allow', 'unallow', 'op', 'deop', 'kick'}


def next_due(value, now):
    if not isinstance(value, str) or not CLOCK.fullmatch(value):
        raise ValueError('Use a UTC time from 00:00 to 23:59')
    hour, minute = map(int, value.split(':'))
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due <= now:
        due += timedelta(days=1)
    return int(due.timestamp())


def utcnow():
    return datetime.now(timezone.utc)


def change_schedule(server, value):
    with LOCK:
        state = ui.accounts.load(SCHEDULES)
        if value == '':
            state.pop(server, None)
        else:
            state[server] = {'time': value, 'due': next_due(value, utcnow()), 'last': None}
        ui.accounts.save(SCHEDULES, state)


def claim(now, names):
    with LOCK:
        state = ui.accounts.load(SCHEDULES)
        for server in sorted(names):
            row = state.get(server)
            if row is not None and row['due'] <= now.timestamp():
                due = row['due']
                row['due'] = next_due(row['time'], now)
                row['last'] = {'scheduled': due, 'state': 'attempted; outcome not recorded'}
                ui.accounts.save(SCHEDULES, state)
                return server, due
    return None


def run_schedule(now):
    item = claim(now, ui.fleet.server_names())
    if item is None:
        return False
    server, due = item
    try:
        code, _ = ui.run_action(server, 'backup')
        outcome = 'success' if code == 0 else f'failed (exit {code})'
    except (OSError, ValueError):
        outcome = 'failed (could not run backup)'
    with LOCK:
        state = ui.accounts.load(SCHEDULES)
        row = state.get(server, {})
        if (row.get('last') or {}).get('scheduled') == due:
            row['last']['state'] = outcome
            ui.accounts.save(SCHEDULES, state)
    print(json.dumps({'event': 'scheduled_backup', 'server': server, 'result': outcome}), flush=True)
    return True


def worker(stop):
    while not stop.is_set():
        try:
            ran = run_schedule(utcnow())
        except (OSError, ValueError, KeyError, TypeError):
            print('Fleet schedule store could not be read or written', file=sys.stderr, flush=True)
            ran = False
        stop.wait(1 if ran else 15)


def player_args(operation, name):
    if not isinstance(operation, str) or operation not in COMMANDS:
        raise ValueError('Unknown player operation')
    if operation in NEEDS_PLAYER:
        if not isinstance(name, str) or not PLAYER.fullmatch(name):
            raise ValueError('Use a valid player name (3 to 16 characters)')
        return (*COMMANDS[operation], name)
    return COMMANDS[operation]


def send_player(server, args):
    env = os.environ.copy()
    env['CONFIG_FILE'] = str(ui.fleet.CONFIG_DIR / (server + '.env'))
    env['MC_PLAYER_MANAGER'] = str(HERE / 'mc-manager.sh')
    env.pop('FLEET_UI_TOKEN', None)
    env.pop('UI_TOKEN', None)
    return subprocess.run(['bash', str(HERE / 'mc-players.sh'), *args], env=env,
                          capture_output=True, text=True, errors='replace', timeout=30).returncode


class Handler(ui.Handler):
    def do_POST(self):
        if self.path != '/api/fleet-tools':
            return super().do_POST()
        if self.headers.get('Origin') != ui.ORIGIN:
            return self.reply(403, {'error': 'Origin rejected'})
        data = self.database()
        if data is None:
            return
        user = self.identity(data)
        if user is None:
            return self.reply(401, {'error': 'Sign in first'})
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 2048 or self.headers.get_content_type() != 'application/json':
                raise ValueError('Invalid request size or type')
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError('Expected a JSON object')
            server, kind = payload.get('server'), payload.get('kind')
            if not isinstance(server, str) or server not in ui.fleet.server_names():
                raise ValueError('Unknown server')
            if kind == 'inspect':
                if not ui.accounts.allowed(data, user, 'status'):
                    return self.reply(403, {'error': 'Permission denied'})
                backup = ui.accounts.allowed(data, user, 'backup')
                with LOCK:
                    schedule = ui.accounts.load(SCHEDULES).get(server) if backup else None
                return self.reply(200, {'backup': backup, 'players': ui.accounts.allowed(data, user, 'players'), 'schedule': schedule})
            if kind == 'schedule':
                if not ui.accounts.allowed(data, user, 'backup'):
                    return self.reply(403, {'error': 'Permission denied'})
                change_schedule(server, payload.get('time'))
                message = 'Schedule saved' if payload.get('time') else 'Schedule removed'
            elif kind == 'player':
                if not ui.accounts.allowed(data, user, 'players'):
                    return self.reply(403, {'error': 'Permission denied'})
                args = player_args(payload.get('operation'), payload.get('name'))
                if not PLAYER_SLOTS.acquire(blocking=False):
                    return self.reply(429, {'error': 'Too many player commands'})
                try:
                    code = send_player(server, args)
                finally:
                    PLAYER_SLOTS.release()
                print(json.dumps({'event': 'fleet_player_command', 'user': user, 'server': server, 'operation': payload.get('operation'), 'exit': code}), flush=True)
                if code:
                    return self.reply(502, {'error': 'Could not send the command. Check server status and logs.'})
                return self.reply(200, {'message': 'Command sent. Check the server console or logs for the result.'})
            else:
                raise ValueError('Unknown tool')
        except (json.JSONDecodeError, UnicodeError, TimeoutError):
            return self.reply(400, {'error': 'Invalid request'})
        except ValueError as exc:
            return self.reply(400, {'error': str(exc)})
        except (OSError, subprocess.TimeoutExpired):
            return self.reply(503, {'error': 'Tool is unavailable; check the local service logs.'})
        print(json.dumps({'event': 'fleet_schedule_changed', 'user': user, 'server': server}), flush=True)
        self.reply(200, {'message': message})


def main():
    # One scheduler per account store on this host, including across processes.
    import fcntl
    lock_dir = SCHEDULES.parent
    lock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(lock_dir / '.fleet-scheduler.lock', os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('Another fleet scheduler is already running for this account directory.')
        javascript = (HERE / 'fleet-dashboard-tools.js').read_text(encoding='utf-8')
        marker = "el('servers').append(card);"
        closing = '</script></html>'
        if ui.HTML.count(marker) != 1 or ui.HTML.count(closing) != 1:
            raise SystemExit('Dashboard template mismatch')
        ui.HTML = ui.HTML.replace(marker, 'attachFleetTools(card, s.name);' + marker).replace(closing, closing.replace('</html>', '<script>' + javascript + '</script></html>'))
        ui.Handler = Handler
        # Start the scheduler only after the authenticated dashboard binds successfully.
        class Server(ui.http.server.ThreadingHTTPServer):
            def serve_forever(self, *args, **kwargs):
                stop = threading.Event()
                thread = threading.Thread(target=worker, args=(stop,), daemon=True)
                thread.start()
                try:
                    return super().serve_forever(*args, **kwargs)
                finally:
                    stop.set()
                    thread.join()
        # Keep the override local to this command invocation.
        ui.http.server.ThreadingHTTPServer = Server
        ui.main()
    finally:
        os.close(fd)


if __name__ == '__main__':
    main()
