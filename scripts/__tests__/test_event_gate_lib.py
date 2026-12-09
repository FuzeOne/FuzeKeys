"""Tests for scripts/event_gate_lib.py.

Asserts the library correctly handles both policy modes, fails on stale entries,
and loads/rejects policy files as expected.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import event_gate_lib as lib  # noqa: E402


def _write_policy(root: str, name: str, data: dict) -> None:
    gov = os.path.join(root, "governance")
    os.makedirs(gov, exist_ok=True)
    with open(os.path.join(gov, name), "w", encoding="utf-8") as f:
        json.dump(data, f)


class TestLoadPolicy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_file_returns_baseline_pending(self):
        policy = lib.load_policy(self.tmp, "nonexistent-policy.json")
        self.assertEqual(policy["mode"], "baseline-pending")
        self.assertEqual(policy["knownUnhandled"], [])

    def test_loads_valid_ratchet_policy(self):
        _write_policy(self.tmp, "test-policy.json", {
            "mode": "ratchet",
            "knownUnhandled": ["a/b.py"],
        })
        policy = lib.load_policy(self.tmp, "test-policy.json")
        self.assertEqual(policy["mode"], "ratchet")
        self.assertEqual(policy["knownUnhandled"], ["a/b.py"])

    def test_loads_baseline_pending_policy(self):
        _write_policy(self.tmp, "bp-policy.json", {
            "mode": "baseline-pending",
            "knownUnhandled": [],
        })
        policy = lib.load_policy(self.tmp, "bp-policy.json")
        self.assertEqual(policy["mode"], "baseline-pending")

    def test_invalid_mode_exits(self):
        _write_policy(self.tmp, "bad.json", {"mode": "unknown"})
        with self.assertRaises(SystemExit) as ctx:
            lib.load_policy(self.tmp, "bad.json")
        self.assertEqual(ctx.exception.code, 1)

    def test_malformed_json_exits(self):
        path = os.path.join(self.tmp, "governance", "bad.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("{not valid json")
        with self.assertRaises(SystemExit) as ctx:
            lib.load_policy(self.tmp, "bad.json")
        self.assertEqual(ctx.exception.code, 1)

    def test_missing_known_unhandled_defaults_to_empty(self):
        _write_policy(self.tmp, "p.json", {"mode": "ratchet"})
        policy = lib.load_policy(self.tmp, "p.json")
        self.assertEqual(policy["knownUnhandled"], [])


class TestEmitFindings(unittest.TestCase):
    def _bp(self, known=None):
        return {"mode": "baseline-pending", "knownUnhandled": known or []}

    def _ratchet(self, known=None):
        return {"mode": "ratchet", "knownUnhandled": known or []}

    def test_baseline_pending_no_findings_returns_0(self):
        rc = lib.emit_findings("g", [], self._bp())
        self.assertEqual(rc, 0)

    def test_baseline_pending_with_findings_returns_0(self):
        rc = lib.emit_findings("g", ["a.py"], self._bp())
        self.assertEqual(rc, 0)

    def test_ratchet_no_findings_returns_0(self):
        rc = lib.emit_findings("g", [], self._ratchet())
        self.assertEqual(rc, 0)

    def test_ratchet_new_violation_returns_1(self):
        rc = lib.emit_findings("g", ["a.py"], self._ratchet())
        self.assertEqual(rc, 1)

    def test_ratchet_known_violation_returns_0(self):
        rc = lib.emit_findings("g", ["a.py"], self._ratchet(known=["a.py"]))
        self.assertEqual(rc, 0)

    def test_ratchet_stale_entry_returns_1(self):
        # entry in knownUnhandled but no longer a finding -> must remove it
        rc = lib.emit_findings("g", [], self._ratchet(known=["was-a-problem.py"]))
        self.assertEqual(rc, 1)

    def test_report_only_always_returns_0_even_in_ratchet(self):
        rc = lib.emit_findings("g", ["a.py"], self._ratchet(), report_only=True)
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
