import http.client
import importlib.util
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('fleet_account_ui', Path(__file__).resolve().parents[1] / 'scripts/mc-fleet-accounts-ui.py')
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)


class FleetAccountHTTP(unittest.TestCase):
    def setUp(self):
        temp = self.enter_temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = Path(temp.name) / 'accounts.json'
        self.data = {}
        for user, role in [('Reader', 'viewer'), ('Runner', 'operator')]:
            ui.accounts.add(self.data, user, role, 'fixture-password')
        ui.accounts.save(db, self.data)
        self.db = db
        for target, name, value in [(ui, 'DB', db), (ui, 'ORIGIN', 'https://<scrubbed-url-domain>'), (ui.fleet, 'server_names', lambda: ['alpha'])]:
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(ui, 'run_action', return_value=(0, 'OK'))
        self.action = p.start()
        self.addCleanup(p.stop)
        ui.SESSIONS.clear()
        ui.ATTEMPTS.clear()
        server = ui.http.server.ThreadingHTTPServer(('127.0.0.1', 0), ui.Handler)
        self.server = server
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def request(self, path, body=None, cookie=None, origin=None):
        headers = {'Origin': origin or ui.ORIGIN}
        if cookie:
            headers['Cookie'] = cookie
        if body is not None:
            headers['Content-Type'] = 'application/json'
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            conn.request('GET' if body is None else 'POST', path, None if body is None else json.dumps(body), headers)
            response = conn.getresponse()
            result = json.loads(response.read())
            return response.status, result, response.getheader('Set-Cookie')
        finally:
            conn.close()

    def login(self, user):
        status, _, cookie = self.request('/api/login', {'username': user, 'password': 'fixture-password'})
        self.assertEqual(status, 200)
        for flag in ('HttpOnly', 'Secure', 'SameSite=Strict'):
            self.assertIn(flag, cookie)
        return cookie.split(';')[0]

    def test_viewer_cannot_mutate(self):
        self.assertEqual(self.request('/api/servers')[0], 401)
        cookie = self.login('Reader')
        self.assertEqual(self.request('/api/servers', cookie=cookie)[1]['actions'], [])
        self.action.reset_mock()
        self.assertEqual(self.request('/api/action', {'server': 'alpha', 'action': 'stop'}, cookie)[0], 403)
        self.action.assert_not_called()

    def test_operator_backup_cross_origin_and_logout(self):
        cookie = self.login('Runner')
        cmd = {'server': 'alpha', 'action': 'backup'}
        self.assertEqual(self.request('/api/action', cmd, cookie, 'https://<scrubbed-url-domain>')[0], 403)
        self.action.assert_not_called()
        self.assertEqual(self.request('/api/action', cmd, cookie)[0], 200)
        self.action.assert_called_once_with('alpha', 'backup')
        self.assertEqual(self.request('/api/logout', {}, cookie)[0], 200)
        self.assertEqual(self.request('/api/servers', cookie=cookie)[0], 401)

    def test_account_removal_revokes_session(self):
        cookie = self.login('Reader')
        del self.data['Reader']
        ui.accounts.save(self.db, self.data)
        self.assertEqual(self.request('/api/servers', cookie=cookie)[0], 401)


if __name__ == '__main__':
    unittest.main()
