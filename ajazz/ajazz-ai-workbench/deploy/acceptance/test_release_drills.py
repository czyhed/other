"""Local-only release evidence must reject stale alarms and the wrong restored sample."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import release_drills as drills


class DrillTests(unittest.TestCase):
    def test_non_fixture_project_rejected_before_docker(self):
        with tempfile.TemporaryDirectory() as logs:
            attempt = subprocess.run(
                [
                    sys.executable,
                    drills.__file__,
                    "alerts",
                    "--project",
                    "production",
                    "--logs",
                    logs,
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(attempt.returncode, 0)
            self.assertIn("ajazz-audit11-", attempt.stderr)
            self.assertEqual(list(Path(logs).iterdir()), [])

    def test_each_projection_needs_its_own_firing_and_matching_recovery(self):
        rows = [
            {
                "projection": p,
                "reason": "heartbeat",
                "status": s,
                "startsAt": "2026-11-03T11:00:00Z",
                "endsAt": e,
            }
            for s, e in [("firing", "0001-01-01T00:00:00Z"), ("resolved", "2026-11-03T11:00:33Z")]
            for p in ("usage", "audit")
        ]
        self.assertTrue(drills.heartbeat_pairs(rows))
        self.assertFalse(drills.heartbeat_pairs(rows[1:]))
        self.assertFalse(drills.heartbeat_pairs(rows[::-1]))
        rows[-1]["startsAt"] = "2026-11-03T10:59:00Z"
        self.assertFalse(drills.heartbeat_pairs(rows))

    def test_readback_rejects_missing_link_category_and_cleanup(self):
        sample = {"categories": {"auth": 1, "system": 2, "model": 1, "skill": 1}, "usage_calls": 1}
        batch = "00000001-" + "ab" * 32
        receipt = {
            "month": "2025-10",
            "batch": batch,
            "rows": {"audit_log": 5, "usage_calls": 1},
            "linked_pairs": 1,
            "linked_pairs_sha256": "14" * 32,
            "removed": {},
            "unknown_scope": 0,
            "audit_legacy_null": 2,
            "usage_legacy_null": 0,
        }
        restored = {k: v for k, v in receipt.items() if k not in ("rows", "removed")}
        restored.update(restored=receipt["rows"], batches=1)
        drills.check_archive(sample, receipt, restored, sample)
        for wrong in [dict(restored, linked_pairs=0), dict(restored, batch="another"),
                      dict(restored, linked_pairs_sha256="ab" * 32)]:
            with self.assertRaises(ValueError):
                drills.check_archive(sample, receipt, wrong, sample)
        with self.assertRaises(ValueError):
            drills.check_archive(sample, dict(receipt, removed={"audit_log": 5}), restored, sample)
        missing = dict(sample, categories={"auth": 2, "model": 1, "system": 2})
        with self.assertRaises(ValueError):
            drills.check_archive(missing, receipt, restored, missing)


if __name__ == "__main__":
    unittest.main()
