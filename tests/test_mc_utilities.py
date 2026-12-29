"""Offline regression tests for plugin and file helpers."""
import importlib.util
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


plugins = load("mc_plugins", "mc-plugins.py")
files = load("mc_files", "mc-files.py")


class UtilitiesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".mc-server-type").write_text("SERVER_TYPE=paper\n")

    def test_plugin_install_and_toggle(self):
        source = self.root / "test.jar"
        with zipfile.ZipFile(source, "w") as z:
            z.writestr("plugin.yml", "name: Test\nversion: 1\nmain: Test")
        folder = plugins.plugin_dir(self.root)
        plugins.install(folder, source)
        self.assertTrue((folder / "test.jar").is_file())
        with self.assertRaises(FileExistsError):
            plugins.install(folder, source)
        self.assertEqual(plugins.main(["--server-dir", str(self.root), "disable", "test.jar"]), 0)
        self.assertEqual(plugins.main(["--server-dir", str(self.root), "enable", "test.jar.disabled"]), 0)

    def test_reject_bad_plugin(self):
        folder = plugins.plugin_dir(self.root)
        for name in ("../escape.jar", "bad.txt", "x.jar/../../bad.jar"):
            with self.assertRaises(ValueError):
                plugins.checked_file(folder, name)
        (self.root / ".mc-server-type").write_text("SERVER_TYPE=fabric\n")
        with self.assertRaises(ValueError):
            plugins.plugin_dir(self.root)

    def test_files_confined(self):
        (self.root / "logs").mkdir()
        (self.root / "logs" / "latest.log").write_text("hello")
        self.assertEqual(files.confined(self.root, "logs/latest.log").read_text(), "hello")
        for path in ("../escape", "/etc/passwd", "logs/../../etc/passwd"):
            with self.assertRaises(ValueError):
                files.confined(self.root, path)
        (self.root / "link").symlink_to("/etc")
        with self.assertRaises(ValueError):
            files.confined(self.root, "link/passwd")


if __name__ == "__main__":
    unittest.main()
