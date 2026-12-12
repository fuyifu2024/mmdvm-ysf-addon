import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import render_configs as configs


class JitterConfig(unittest.TestCase):
    def setUp(self):
        self.values = configs.parse_env(ROOT / "config.example.env")
        self.values["MODEM_PORT"] = "/dev/null"

    def test_old_config_bypasses_buffer(self):
        self.values.pop("YSF_JITTER_MAX_MS")
        self.assertEqual(configs.validate(self.values)["ysf_jitter"], 0)

    def test_bounds(self):
        for bad in ("-1", "601", "5000", "1.5", "on", ""):
            with self.subTest(bad=bad), self.assertRaises(configs.ConfigError):
                configs.validate(dict(self.values, YSF_JITTER_MAX_MS=bad))

    def test_render(self):
        self.values["YSF_JITTER_MAX_MS"] = "600"
        with TemporaryDirectory() as tmp:
            configs.render(configs.validate(self.values), Path(tmp), "pi5")
            ini = (Path(tmp) / "etc/YSFGateway.ini").read_text()
            self.assertIn("JitterMaxMs=600\n", ini)
            self.assertIn("Reconnect=1\n", ini)
