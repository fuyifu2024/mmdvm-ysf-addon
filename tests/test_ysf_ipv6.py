import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import addon_config
import render_configs as configs


class ReflectorAddressTests(unittest.TestCase):
    def setUp(self):
        self.values = configs.parse_env(ROOT / "config.example.env")
        self.values["MODEM_PORT"] = "/dev/null"

    def render_host(self, host):
        values = configs.validate(dict(self.values, REFLECTOR_HOST=host))
        with TemporaryDirectory() as tmp:
            configs.render(values, Path(tmp), "pi5")
            etc = Path(tmp) / "etc"
            imported = addon_config.import_existing_install(etc)
            self.assertEqual(imported.values["REFLECTOR_HOST"], values["host"])
            return json.loads((etc / "YSFHosts.json").read_text())["reflectors"][0]

    def test_ipv6_only(self):
        row = self.render_host("2001:0db8:0:1::A")
        self.assertIsNone(row["ipv4"])
        self.assertEqual(row["ipv6"], "2001:db8:0:1::a")
        self.assertEqual(row["port"], 42000)

    def test_existing_hosts(self):
        for host in ("192.0.2.1", "ysf.example.org"):
            row = self.render_host(host)
            self.assertEqual(row["ipv4"], host)
            self.assertIsNone(row["ipv6"])

    def test_invalid_endpoints(self):
        for host in ("::", "bad::addr", "[::1]:42000", "::ffff:192.0.2.1",
                     "ff02::1", "fe80::1%wlan0", "2001:db8::1%eth0"):
            with self.subTest(host=host), self.assertRaises(configs.ConfigError):
                configs.validate(dict(self.values, REFLECTOR_HOST=host))
