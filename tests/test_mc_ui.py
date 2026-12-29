#!/usr/bin/env python3
"""Unit tests for the zero-dependency Fabric MC Manager Web UI."""

from __future__ import annotations

import http.client
import http.server
import importlib.util
import io
import json
import os
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
UI_PATH = REPO_ROOT / "scripts" / "mc-ui.py"


def load_ui_module():
    spec = importlib.util.spec_from_file_location("mc_ui", UI_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_valid_jar_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("fabric.mod.json", '{"id":"example","version":"1.0.0"}')
    return buf.getvalue()


class MockMetaHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return

    def do_GET(self):  # noqa: N802
        data = {
            "/v2/versions/game": [
                {"version": "1.21.4-rc1", "stable": False},
                {"version": "1.21.3", "stable": True},
            ],
            "/v2/versions/loader": [{"version": "0.16.10", "stable": True}],
            "/v2/versions/installer": [{"version": "1.0.1", "stable": True}],
        }
        if self.path not in data:
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps(data[self.path]).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestMcUi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mc_dir = self.root / "server"
        self.mods_dir = self.mc_dir / "mods"
        self.backup_dir = self.root / "backups"
        self.mods_dir.mkdir(parents=True)
        self.backup_dir.mkdir(parents=True)
        (self.mc_dir / "eula.txt").write_text("eula=true\n", encoding="utf-8")
        (self.mods_dir / "lithium.jar").write_bytes(make_valid_jar_bytes())
        (self.mods_dir / "old.jar.disabled").write_bytes(make_valid_jar_bytes())
        (self.backup_dir / "mc_backup_20261228_120000.tar.gz").write_bytes(b"tar-bytes")

        self.mock_manager = self.root / "mock-manager.sh"
        self.mock_manager.write_text(
            "#!/usr/bin/env bash\n"
            "if [[ \"$1\" == \"stats\" ]]; then\n"
            "  echo 'Status: RUNNING (1234.mc-server)'\n"
            "  echo '  PID  PPID %CPU %MEM   RSS     ELAPSED CMD'\n"
            "  echo ' 1234     1 12.5 25.0 2097152 01:23:45 java -jar fabric-server-launch.jar nogui'\n"
            "  exit 0\n"
            "fi\n"
            "echo \"mock:$*\"\n",
            encoding="utf-8",
        )
        os.chmod(self.mock_manager, 0o755)

        self.env_patch = mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
        self.env_patch.start()
        self.meta_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockMetaHandler)
        self.meta_port = self.meta_server.server_address[1]
        self.meta_thread = threading.Thread(target=self.meta_server.serve_forever, daemon=True)
        self.meta_thread.start()

        self.ui = load_ui_module()
        self.ui.MANAGER_SCRIPT = self.mock_manager
        self.ui.MC_DIR = self.mc_dir
        self.ui.BACKUP_DIR = self.backup_dir
        self.ui.UI_TOKEN = "secret-token"
        self.ui.FABRIC_META_URL = f"http://127.0.0.1:{self.meta_port}"

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self.ui.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.meta_server.shutdown()
        self.meta_server.server_close()
        self.env_patch.stop()
        self.tmp.cleanup()

    def req(self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def test_index_serves_html_with_security_headers(self):
        status, headers, raw = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Fabric MC Manager", raw)
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertIn("Content-Security-Policy", headers)

    def test_token_auth_required_on_api(self):
        status, _, _ = self.req("GET", "/api/status")
        self.assertEqual(status, 401)
        status, _, _ = self.req("GET", "/api/status", headers={"X-UI-Token": "wrong"})
        self.assertEqual(status, 401)
        status, _, raw = self.req("GET", "/api/status", headers={"X-UI-Token": "secret-token"})
        self.assertEqual(status, 200)
        data = json.loads(raw.decode("utf-8"))
        self.assertTrue(data["running"])
        self.assertEqual(data["process"]["cpu"], "12.5")
        self.assertEqual(data["enabledMods"], 1)
        self.assertEqual(data["totalMods"], 2)
        self.assertEqual(data["backupCount"], 1)
        self.assertEqual(data["eula"], "accepted")
        self.assertNotIn("secret-token", raw.decode("utf-8"))

    def test_status_does_not_recursively_scan_world_files(self):
        world = self.mc_dir / "world"
        world.mkdir()
        (world / "level.dat").write_bytes(b"world")
        with mock.patch.object(self.ui, "_dir_size_bytes", side_effect=AssertionError("unexpected scan")):
            status, _, raw = self.req("GET", "/api/status", headers={"X-UI-Token": "secret-token"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["worldCount"], 1)
        status, _, raw = self.req("GET", "/api/worlds", headers={"X-UI-Token": "secret-token"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["worlds"][0]["sizeBytes"], 5)

    def test_storage_reports_filesystem_usage(self):
        status, _, raw = self.req("GET", "/api/status", headers={"X-UI-Token": "secret-token"})
        self.assertEqual(status, 200)
        for disk in json.loads(raw)["storage"].values():
            self.assertGreater(disk["totalBytes"], 0)
            self.assertGreaterEqual(disk["freeBytes"], 0)
            self.assertLessEqual(disk["freeBytes"], disk["totalBytes"])
        self.assertEqual(
            self.ui.get_disk_usage(self.root / "not-created" / "yet")["totalBytes"],
            self.ui.get_disk_usage(self.root)["totalBytes"],
        )

    def test_manager_timeout_runs_cleanup_and_returns_error(self):
        self.mock_manager.write_text(
            "#!/usr/bin/env bash\n"
            "trap 'echo cleaned; exit 143' TERM\n"
            "sleep 30\n",
            encoding="utf-8",
        )
        code, out, err = self.ui.run_manager(["backup"], timeout=0.2)
        self.assertEqual(code, 124)
        self.assertIn("cleaned", out)
        self.assertIn("timed out", err)

    def test_manager_failure_returns_error_status(self):
        self.mock_manager.write_text("#!/usr/bin/env bash\necho failed >&2\nexit 1\n", encoding="utf-8")
        status, _, raw = self.req("GET", "/api/status", headers={"X-UI-Token": "secret-token"})
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(raw)["error"], "failed")

    def test_non_ascii_token_does_not_crash_handler(self):
        status, _, _ = self.req("GET", "/api/status", headers={"X-UI-Token": "é"})
        self.assertEqual(status, 401)

    def test_mods_and_backups_listing(self):
        hdr = {"X-UI-Token": "secret-token"}
        status, _, raw = self.req("GET", "/api/mods", headers=hdr)
        self.assertEqual(status, 200)
        names = [m["name"] for m in json.loads(raw)["mods"]]
        self.assertEqual(names, ["lithium.jar", "old.jar.disabled"])

        status, _, raw = self.req("GET", "/api/backups", headers=hdr)
        self.assertEqual(status, 200)
        backups = json.loads(raw)["backups"]
        self.assertEqual(backups[0]["name"], "mc_backup_20261228_120000.tar.gz")

    def test_mod_upload_validation(self):
        hdr = {"X-UI-Token": "secret-token", "Content-Type": "application/octet-stream"}

        # Reject path traversal
        status, _, _ = self.req(
            "POST", "/api/mods/upload", body=make_valid_jar_bytes(), headers={**hdr, "X-Filename": "../evil.jar"}
        )
        self.assertEqual(status, 400)

        # Reject invalid ZIP
        status, _, _ = self.req(
            "POST", "/api/mods/upload", body=b"not-a-zip", headers={**hdr, "X-Filename": "bad.jar"}
        )
        self.assertEqual(status, 400)

        # Accept a new valid JAR, but never silently overwrite an installed mod.
        status, _, _ = self.req(
            "POST", "/api/mods/upload", body=make_valid_jar_bytes(), headers={**hdr, "X-Filename": "sodium.jar"}
        )
        self.assertEqual(status, 200)
        self.assertTrue((self.mods_dir / "sodium.jar").is_file())
        status, _, raw = self.req(
            "POST", "/api/mods/upload", body=make_valid_jar_bytes(), headers={**hdr, "X-Filename": "sodium.jar"}
        )
        self.assertEqual(status, 409)
        self.assertIn(b"already exists", raw)

    def test_external_bind_requires_authentication(self):
        with mock.patch.object(self.ui, "UI_HOST", "0.0.0.0"), mock.patch.object(self.ui, "UI_TOKEN", ""):
            with self.assertRaises(SystemExit):
                self.ui.main()

    def test_fabric_versions_and_install_validation(self):
        hdr = {"X-UI-Token": "secret-token"}
        status, _, raw = self.req("GET", "/api/fabric/versions", headers=hdr)
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data["game"][0]["version"], "1.21.3")
        self.assertEqual(data["loader"][0]["version"], "0.16.10")
        self.assertEqual(data["installer"][0]["version"], "1.0.1")

        # Reject invalid version string
        status, _, _ = self.req(
            "POST",
            "/api/fabric/install",
            body=json.dumps({"mc": "1.21; rm -rf /", "loader": "latest", "installer": "latest"}).encode("utf-8"),
            headers={**hdr, "Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)

        # Accept valid version string
        status, _, raw = self.req(
            "POST",
            "/api/fabric/install",
            body=json.dumps({"mc": "1.21.3", "loader": "0.16.10", "installer": "1.0.1"}).encode("utf-8"),
            headers={**hdr, "Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertIn("mock:fabric-install 1.21.3 0.16.10 1.0.1", json.loads(raw)["output"])

    def test_post_security_and_validation_guards(self):
        hdr = {"X-UI-Token": "secret-token", "Content-Type": "application/json"}

        # Reject cross-origin POST requests
        status, _, _ = self.req(
            "POST",
            "/api/cmd",
            body=json.dumps({"cmd": "list"}).encode("utf-8"),
            headers={**hdr, "Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)

        # Allow same-origin POST requests
        status, _, _ = self.req(
            "POST",
            "/api/cmd",
            body=json.dumps({"cmd": "list"}).encode("utf-8"),
            headers={**hdr, "Origin": f"http://127.0.0.1:{self.port}"},
        )
        self.assertEqual(status, 200)

        # Reject control characters in /api/cmd
        status, _, _ = self.req(
            "POST",
            "/api/cmd",
            body=json.dumps({"cmd": "say hi\nstop"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 400)

        # Reject non-boolean enable in /api/mods/toggle
        status, _, _ = self.req(
            "POST",
            "/api/mods/toggle",
            body=json.dumps({"name": "lithium.jar", "enable": "false"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 400)

        # Reject invalid UI_PORT
        with mock.patch.object(self.ui, "UI_PORT", 70000):
            with self.assertRaises(SystemExit):
                self.ui.main()

    def test_loaders_and_server_install(self):
        hdr = {"X-UI-Token": "secret-token", "Content-Type": "application/json"}

        status, _, raw = self.req("GET", "/api/loaders", headers=hdr)
        self.assertEqual(status, 200)
        ids = {item["id"] for item in json.loads(raw)["loaders"]}
        for expected in ("fabric", "quilt", "paper", "folia", "purpur", "vanilla", "forge", "neoforge", "pumpkin"):
            self.assertIn(expected, ids)

        # Reject unsupported loader
        status, _, _ = self.req(
            "POST",
            "/api/server/install",
            body=json.dumps({"type": "badloader", "mc": "latest"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 400)

        # Install Pumpkin
        status, _, raw = self.req(
            "POST",
            "/api/server/install",
            body=json.dumps({"type": "pumpkin", "mc": "latest"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 200)
        self.assertIn("mock:install pumpkin latest", json.loads(raw)["output"])

        # Install Paper
        status, _, raw = self.req(
            "POST",
            "/api/server/install",
            body=json.dumps({"type": "paper", "mc": "26.3"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 200)
        self.assertIn("mock:install paper 26.3", json.loads(raw)["output"])

        # Install NeoForge with loader version
        status, _, raw = self.req(
            "POST",
            "/api/server/install",
            body=json.dumps({"type": "neoforge", "mc": "26.3", "loader": "26.3.0.119"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 200)
        self.assertIn("mock:install neoforge 26.3 26.3.0.119", json.loads(raw)["output"])

    def test_worlds_and_loader_switching(self):
        hdr = {"X-UI-Token": "secret-token", "Content-Type": "application/json"}

        # Create a world folder with level.dat and server.properties
        world_dir = self.mc_dir / "survival_s2"
        world_dir.mkdir(parents=True)
        (world_dir / "level.dat").write_bytes(b"nbt")
        (self.mc_dir / "server.properties").write_text("level-name=survival_s2\n", encoding="utf-8")

        status, _, raw = self.req("GET", "/api/worlds", headers=hdr)
        self.assertEqual(status, 200)
        wdata = json.loads(raw)
        self.assertEqual(wdata["activeWorld"], "survival_s2")
        self.assertTrue(any(w["name"] == "survival_s2" and w["active"] for w in wdata["worlds"]))

        # Reject invalid world name
        status, _, _ = self.req(
            "POST",
            "/api/worlds/use",
            body=json.dumps({"name": "../bad"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 400)

        # Use and create world invoke manager script
        status, _, raw = self.req(
            "POST",
            "/api/worlds/use",
            body=json.dumps({"name": "survival_s2"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 200)
        self.assertIn("mock:world use survival_s2", json.loads(raw)["output"])

        status, _, raw = self.req(
            "POST",
            "/api/worlds/create",
            body=json.dumps({"name": "skyblock", "seed": "42"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 200)
        self.assertIn("mock:world create skyblock 42", json.loads(raw)["output"])

        # Switch loader
        status, _, _ = self.req(
            "POST",
            "/api/loaders/switch",
            body=json.dumps({"type": "badloader"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 400)

        status, _, raw = self.req(
            "POST",
            "/api/loaders/switch",
            body=json.dumps({"type": "pumpkin"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 200)
        self.assertIn("mock:switch pumpkin", json.loads(raw)["output"])

    def test_settings_ram_and_web_cli(self):
        hdr = {"X-UI-Token": "secret-token", "Content-Type": "application/json"}
        cfg_file = self.root / ".env"

        with mock.patch.dict(os.environ, {"MC_CONFIG_FILE": str(cfg_file)}):
            status, _, raw = self.req("GET", "/api/settings", headers=hdr)
            self.assertEqual(status, 200)
            sdata = json.loads(raw)
            self.assertIn("MIN_RAM", sdata["env"])
            self.assertIn("motd", sdata["properties"])
            self.assertEqual(sdata["configFile"], str(cfg_file))
            self.assertEqual(sdata["eula"], "accepted")
            self.assertIn("systemMemory", sdata)

            # Reject invalid RAM format
            status, _, _ = self.req(
                "POST",
                "/api/settings/env",
                body=json.dumps({"MIN_RAM": "4XB"}).encode("utf-8"),
                headers=hdr,
            )
            self.assertEqual(status, 400)

            # Reject MIN_RAM > MAX_RAM
            status, _, _ = self.req(
                "POST",
                "/api/settings/env",
                body=json.dumps({"MIN_RAM": "8G", "MAX_RAM": "4G"}).encode("utf-8"),
                headers=hdr,
            )
            self.assertEqual(status, 400)

            # Save valid RAM & backup settings
            status, _, raw = self.req(
                "POST",
                "/api/settings/env",
                body=json.dumps({"MIN_RAM": "3g", "MAX_RAM": "6G", "KEEP_BACKUPS": "10"}).encode("utf-8"),
                headers=hdr,
            )
            self.assertEqual(status, 200)
            saved_env = json.loads(raw)["env"]
            self.assertEqual(saved_env["MIN_RAM"], "3G")
            self.assertEqual(saved_env["MAX_RAM"], "6G")
            self.assertIn("MAX_RAM=6G", cfg_file.read_text(encoding="utf-8"))

            # Save server.properties
            status, _, _ = self.req(
                "POST",
                "/api/settings/properties",
                body=json.dumps({"difficulty": "invalid"}).encode("utf-8"),
                headers=hdr,
            )
            self.assertEqual(status, 400)

            (self.mc_dir / "eula.txt").write_text("eula=false\n", encoding="utf-8")
            status, _, raw = self.req(
                "POST",
                "/api/settings/properties",
                body=json.dumps(
                    {
                        "acceptEula": True,
                        "motd": "My Cool Server",
                        "max-players": "30",
                        "difficulty": "hard",
                    }
                ).encode("utf-8"),
                headers=hdr,
            )
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)["eula"], "accepted")
            self.assertIn("eula=true", (self.mc_dir / "eula.txt").read_text(encoding="utf-8"))
            props_text = (self.mc_dir / "server.properties").read_text(encoding="utf-8")
            self.assertIn("motd=My Cool Server", props_text)
            self.assertIn("difficulty=hard", props_text)

        # Web CLI: reject disallowed command
        status, _, _ = self.req(
            "POST",
            "/api/cli",
            body=json.dumps({"command": "install-service"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 400)

        # Web CLI: allow valid command (with optional script prefix)
        status, _, raw = self.req(
            "POST",
            "/api/cli",
            body=json.dumps({"command": "./scripts/mc-manager.sh loaders installed"}).encode("utf-8"),
            headers=hdr,
        )
        self.assertEqual(status, 200)
        self.assertIn("mock:loaders installed", json.loads(raw)["output"])


if __name__ == "__main__":
    unittest.main()
