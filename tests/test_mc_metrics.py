import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("mc_metrics", Path(__file__).resolve().parents[1] / "scripts/mc-metrics.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class MetricsTests(unittest.TestCase):
    def test_supported(self):
        result = module.parse_metrics("TPS: 19.8 MSPT: 42.5")
        self.assertEqual(result["tps"], 19.8)
        self.assertEqual(result["mspt"], 42.5)
        self.assertIsNone(result["ping"])

    def test_unavailable(self):
        result = module.parse_metrics("Server started")
        self.assertIsNone(result["tps"])
        self.assertIsNone(result["mspt"])

    def test_invalid(self):
        result = module.parse_metrics("TPS: 900 MSPT: 999999")
        self.assertIsNone(result["tps"])
        self.assertIsNone(result["mspt"])


if __name__ == "__main__":
    unittest.main()
