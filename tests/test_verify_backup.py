"""Regression tests for the standalone backup archive verifier."""
import importlib.util
import io
import pathlib
import tarfile
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "verify-backup.py"
spec = importlib.util.spec_from_file_location("verify_backup", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class VerifyBackupTests(unittest.TestCase):
    def test_valid_archive(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "backup.tar.gz"
            with tarfile.open(p, "w:gz") as tf:
                data = b"world data"
                info = tarfile.TarInfo("world/level.dat")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            module.verify(p)

    def test_reject_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "backup.tar.gz"
            with tarfile.open(p, "w:gz") as tf:
                info = tarfile.TarInfo("../escape")
                info.size = 1
                tf.addfile(info, io.BytesIO(b"x"))
            with self.assertRaises(ValueError):
                module.verify(p)

    def test_reject_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "backup.tar.gz"
            with tarfile.open(p, "w:gz") as tf:
                info = tarfile.TarInfo("link")
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tf.addfile(info)
            with self.assertRaises(ValueError):
                module.verify(p)

    def test_reject_truncated(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "backup.tar.gz"
            with tarfile.open(p, "w:gz") as tf:
                data = b"a" * 65536
                info = tarfile.TarInfo("world/level.dat")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            p.write_bytes(p.read_bytes()[:12])
            with self.assertRaises(ValueError):
                module.verify(p)


if __name__ == "__main__":
    unittest.main()
