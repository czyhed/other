"""Offline preflight regressions. Run: python3 -I test_check_config.py."""
import copy
import importlib.util
from pathlib import Path
import unittest

MODULE = Path(__file__).with_name("check_config.py")
spec = importlib.util.spec_from_file_location("check_config", MODULE)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "services": {
                "api": {"ports": [{"host_ip": "127.0.0.1", "target": 8000,
                                    "published": "8000"}]},
                "magpie": {"image": "registry.invalid/gateway@sha256:" + "a" * 64},
                "postgres": {},
                "redis": {},
            }
        }

    def test_accepts_digest_and_loopback_only_api(self):
        checker.validate_config(self.config)

    def test_rejects_absent_or_invalid_digest(self):
        for image in ("registry.invalid/gateway:latest", "", "gateway@sha256:bad",
                      "gateway@sha256:" + "a" * 63, "@sha256:" + "a" * 64):
            with self.subTest(image=image), self.assertRaisesRegex(ValueError, "digest"):
                config = copy.deepcopy(self.config)
                config["services"]["magpie"]["image"] = image
                checker.validate_config(config)

    def test_rejects_private_services_with_host_ports(self):
        for service in ("magpie", "postgres", "redis"):
            with self.subTest(service=service), self.assertRaisesRegex(ValueError, "published"):
                config = copy.deepcopy(self.config)
                config["services"][service]["ports"] = [{"target": 41000}]
                checker.validate_config(config)

    def test_rejects_non_loopback_api_binding(self):
        for host in (None, "0.0.0.0", "192.0.2.1", "::"):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "loopback"):
                config = copy.deepcopy(self.config)
                config["services"]["api"]["ports"][0]["host_ip"] = host
                checker.validate_config(config)

    def test_rejects_host_network_bypass(self):
        for service in self.config["services"]:
            with self.subTest(service=service), self.assertRaisesRegex(ValueError, "host network"):
                config = copy.deepcopy(self.config)
                config["services"][service]["network_mode"] = "host"
                checker.validate_config(config)

    def test_rejects_missing_api_binding(self):
        del self.config["services"]["api"]["ports"]
        with self.assertRaisesRegex(ValueError, "loopback"):
            checker.validate_config(self.config)


if __name__ == "__main__":
    unittest.main()
