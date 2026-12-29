import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("mc_accounts", Path(__file__).resolve().parents[1] / "scripts/mc-accounts.py")
accounts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(accounts)


class AccountTests(unittest.TestCase):
    def test_add_auth_and_permissions(self):
        data = {}
        accounts.add(data, "Steve_1", "viewer", "long-test-password")
        self.assertTrue(accounts.authenticate(data, "Steve_1", "long-test-password"))
        self.assertFalse(accounts.authenticate(data, "Steve_1", "wrong"))
        self.assertTrue(accounts.allowed(data, "Steve_1", "status"))
        self.assertFalse(accounts.allowed(data, "Steve_1", "stop"))
        with self.assertRaises(ValueError):
            accounts.add(data, "Steve_1", "admin", "long-test-password")

    def test_bad_password_and_username(self):
        for name, password in (("../bad", "long-test-password"), ("Steve", "short")):
            with self.assertRaises(ValueError):
                accounts.add({}, name, "viewer", password)

    def test_private_file_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "accounts.json"
            accounts.save(path, {"demo": {"role": "viewer"}})
            self.assertEqual(accounts.load(path)["demo"]["role"], "viewer")
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                path.chmod(0o644)
                with self.assertRaises(ValueError):
                    accounts.load(path)
                link = Path(tmp) / "link.json"
                link.symlink_to(path)
                with self.assertRaises(ValueError):
                    accounts.load(link)


if __name__ == "__main__":
    unittest.main()
