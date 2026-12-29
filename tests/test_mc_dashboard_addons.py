import http.client
import importlib.util
import io
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('mc_dashboard', Path(__file__).resolve().parents[1] / 'scripts/mc-dashboard.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


def plugin_bytes():
    result = io.BytesIO()
    with zipfile.ZipFile(result, 'w') as archive:
        archive.writestr('plugin.yml', 'name: Test\nversion: 1\nmain: Test')
    return result.getvalue()


class AddonTests(unittest.TestCase):
    def test_archive_upload_toggle_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'plugins'
            raw = plugin_bytes()
            app.receive(io.BytesIO(raw), len(raw), folder, 'plugins', 'Test.jar')
            with self.assertRaises(FileExistsError):
                app.receive(io.BytesIO(raw), len(raw), folder, 'plugins', 'Test.jar')
            app.change_file(folder, 'disable', 'Test.jar')
            self.assertFalse(app.packages(folder)[0]['enabled'])
            app.change_file(folder, 'enable', 'Test.jar.disabled')
            self.assertEqual((folder / 'Test.jar').read_bytes(), raw)
            with self.assertRaises(ValueError):
                app.change_file(folder, 'remove', '../Test.jar')
            with self.assertRaises(ValueError):
                app.receive(io.BytesIO(raw), len(raw), folder, 'mods', 'NotAMod.jar')
            self.assertFalse((folder / 'NotAMod.jar').exists())

    def test_target_uses_named_server_and_rejects_wrong_loader(self):
        with tempfile.TemporaryDirectory() as directory:
            d = Path(directory)
            for name, loader in [('alpha', 'paper'), ('beta', 'fabric')]:
                root = d / name
                root.mkdir()
                (d / f'{name}.env').write_text(f'MC_DIR="{root}"\nSERVER_TYPE={loader}\n', encoding='utf-8')
            with patch.object(app.ui.fleet, 'CONFIG_DIR', d), patch.dict(app.os.environ, {'MC_DIR': ''}):
                self.assertEqual(app.target('alpha', 'plugins')[1], d / 'alpha/plugins')
                self.assertEqual(app.target('beta', 'mods')[1], d / 'beta/mods')
                with self.assertRaises(ValueError):
                    app.target('alpha', 'mods')
                (d / 'beta/mods').symlink_to(d / 'alpha', target_is_directory=True)
                with self.assertRaises(ValueError):
                    app.target('beta', 'mods')

    def test_http_origin_and_viewer_rejection(self):
        class TestHandler(app.Handler):
            def database(self):
                return {'Viewer': {'role': 'viewer'}}

            def identity(self, data):
                return 'Viewer'

        srv = app.ui.http.server.ThreadingHTTPServer(('127.0.0.1', 0), TestHandler)
        thread = threading.Thread(target=srv.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(srv.shutdown)
        for origin, expected in [('https://<scrubbed-url-domain>', 'Origin rejected'), (app.ui.ORIGIN, 'Add-on management requires an administrator')]:
            with patch.object(app, 'target') as target:
                conn = http.client.HTTPConnection('127.0.0.1', srv.server_port, timeout=5)
                try:
                    conn.request('POST', '/api/addons', json.dumps({'kind': 'plugins', 'action': 'list', 'server': 'alpha'}), {'Origin': origin, 'Content-Type': 'application/json'})
                    response = conn.getresponse()
                    self.assertEqual(response.status, 403)
                    self.assertEqual(json.loads(response.read())['error'], expected)
                finally:
                    conn.close()
                target.assert_not_called()
