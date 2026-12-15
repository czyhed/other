"""Focused offline checks; live release HTTP belongs to the preview owner."""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


class BusinessGate(unittest.TestCase):
    def setUp(self):
        path = HERE / "release_business.py"
        self.assertTrue(path.is_file(), "missing business gate")
        spec = importlib.util.spec_from_file_location("release_business", path)
        self.gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.gate)

    def test_credentials_only_go_to_exact_loopback_tls_origin(self):
        self.assertEqual(
            self.gate.local_origin("https://127.0.0.1:23456"), "https://127.0.0.1:23456"
        )
        for origin in (
            "http://127.0.0.1:23456",
            "https://example.org:23456",
            "https://127.0.0.1:23456/path",
            "https://user@127.0.0.1:23456",
        ):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                self.gate.local_origin(origin)

    def test_no_shared_or_symlinked_secret_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "input"
            p.write_text("temporary-test-value\n")
            p.chmod(0o644)
            with self.assertRaises(ValueError):
                self.gate.private_input(p)
            p.chmod(0o600)
            self.assertEqual(self.gate.private_input(p), "temporary-test-value")
            link = p.with_suffix(".link")
            link.symlink_to(p)
            with self.assertRaises((OSError, ValueError)):
                self.gate.private_input(link)

    def test_link_requires_same_call_and_request_exact_snapshot_and_confirmed_tokens(self):
        model = "fixture/release-chat"
        row = {
            "model_id": model,
            "call_id": "call1",
            "request_id": "req2",
            "employee_id": "emp",
            "department_id": "dept",
            "status": "completed",
            "dispatched": True,
            "usage_status": "confirmed",
            "input_tokens": 5,
            "output_tokens": 3,
            "total_tokens": 8,
            "price_version": "release-v1",
            "input_usd_per_million": "2",
            "output_usd_per_million": "4",
            "cost_usd": "0.000022",
        }

        def verify(r):
            self.gate.verify_usage(r, model, "call1", "req2", "emp", "dept")

        verify(row)
        for field, bad in {
            "call_id": "different",
            "request_id": "old",
            "department_id": "old",
            "usage_status": "unknown",
            "output_tokens": 9,
            "price_version": "old",
            "input_usd_per_million": "1",
            "cost_usd": "0.000000",
        }.items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify(row | {field: bad})
        row.update(
            model_id="fixture/release-unpriced",
            price_version=None,
            input_usd_per_million=None,
            output_usd_per_million=None,
            cost_usd=None,
        )
        model = row["model_id"]
        verify(row)
        with self.assertRaises(ValueError):
            verify(row | {"cost_usd": "0"})

    def test_unpriced_aggregate_must_not_turn_unknown_cost_into_zero(self):
        metric = {
            "group_id": "dept",
            "dispatched_calls": 1,
            "confirmed_tokens": 8,
            "unpriced_calls": 1,
            "cost_usd": None,
        }
        self.assertTrue(hasattr(self.gate, "verify_group"), "gate must check the unpriced subtotal")
        self.gate.verify_group(metric, "dept", "fixture/release-unpriced")
        for changes in ({"cost_usd": "0.000000"}, {"unpriced_calls": 0}, {"group_id": "another"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.gate.verify_group(metric | changes, "dept", "fixture/release-unpriced")

    def test_fixture_rejects_production_before_loading_or_connecting_to_services(self):
        script = HERE / "release_fixture.py"
        self.assertTrue(script.is_file(), "missing release fixture")
        p = subprocess.run(
            [sys.executable, "-I", str(script)],
            env={"APP_ENV": "production"},
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("isolated release fixture", p.stderr)


if __name__ == "__main__":
    unittest.main()
