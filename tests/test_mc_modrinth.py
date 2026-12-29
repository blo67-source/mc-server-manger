import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("mc_modrinth", Path(__file__).resolve().parents[1] / "scripts/mc-modrinth.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class ModrinthTests(unittest.TestCase):
    def setUp(self):
        self.file = {"filename": "example.jar", "primary": True, "url": "https://<scrubbed-url-domain>/data/a/versions/b/example.jar", "hashes": {"sha512": "a" * 128}}
        self.version = {"loaders": ["fabric"], "game_versions": ["1.21.1"], "version_type": "release", "environment": "server_only", "dependencies": [], "files": [self.file]}

    def test_valid(self):
        self.assertEqual(mod.select_version([self.version], "fabric", "1.21.1"), self.file)

    def test_reject_wrong_loader(self):
        with self.assertRaises(ValueError):
            mod.select_version([self.version], "forge", "1.21.1")

    def test_reject_required_dependency(self):
        self.version["dependencies"] = [{"dependency_type": "required", "project_id": "abc"}]
        with self.assertRaises(ValueError):
            mod.select_version([self.version], "fabric", "1.21.1")

    def test_reject_untrusted_download(self):
        self.file["url"] = "https://<scrubbed-url-domain>/evil.jar"
        with self.assertRaises(ValueError):
            mod.select_version([self.version], "fabric", "1.21.1")

    def test_reject_missing_hash(self):
        self.file["hashes"] = {}
        with self.assertRaises(ValueError):
            mod.select_version([self.version], "fabric", "1.21.1")


if __name__ == "__main__":
    unittest.main()
