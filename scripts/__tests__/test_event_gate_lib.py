"""Tests for scripts/event_gate_lib.py.

Verifies policy loading, mode extraction, and finding application.
Run: python -m unittest discover -s scripts/__tests__ -p 'test_event_gate_lib.py' -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

# Allow importing event_gate_lib from the scripts directory
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from scripts.event_gate_lib import (
    apply_findings,
    get_known,
    get_mode,
    load_policy,
)


class TestLoadPolicy(unittest.TestCase):
    def test_missing_file_returns_fail_mode(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # No governance directory at all
            policy = load_policy(tmpdir, "event-envelope")
        self.assertEqual(policy.get("mode"), "fail")
        self.assertEqual(policy.get("knownUnhandled"), [])

    def test_valid_policy_returns_correct_data(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            gov_dir = os.path.join(tmpdir, "governance")
            os.makedirs(gov_dir)
            policy_data = {
                "mode": "ratchet",
                "knownUnhandled": ["foo.py:Bar", "baz.py:Qux"],
            }
            with open(os.path.join(gov_dir, "event-envelope-policy.json"), "w") as fh:
                json.dump(policy_data, fh)
            policy = load_policy(tmpdir, "event-envelope")
        self.assertEqual(policy["mode"], "ratchet")
        self.assertIn("foo.py:Bar", policy["knownUnhandled"])

    def test_malformed_json_raises_runtime_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            gov_dir = os.path.join(tmpdir, "governance")
            os.makedirs(gov_dir)
            with open(os.path.join(gov_dir, "outbox-policy.json"), "w") as fh:
                fh.write("{not valid json")
            with self.assertRaises(RuntimeError):
                load_policy(tmpdir, "outbox")


class TestGetMode(unittest.TestCase):
    def test_known_values(self):
        self.assertEqual(get_mode({"mode": "baseline-pending"}), "baseline-pending")
        self.assertEqual(get_mode({"mode": "ratchet"}), "ratchet")
        self.assertEqual(get_mode({"mode": "fail"}), "fail")

    def test_unknown_value_returns_fail(self):
        self.assertEqual(get_mode({"mode": "unknown-value"}), "fail")

    def test_missing_mode_returns_fail(self):
        self.assertEqual(get_mode({}), "fail")


class TestGetKnown(unittest.TestCase):
    def test_returns_set(self):
        policy = {"knownUnhandled": ["a.py:Foo", "b.py:Bar"]}
        result = get_known(policy)
        self.assertIsInstance(result, set)
        self.assertIn("a.py:Foo", result)

    def test_missing_known_returns_empty_set(self):
        self.assertEqual(get_known({}), set())


class TestApplyFindings(unittest.TestCase):
    def test_baseline_pending_always_returns_zero(self):
        policy = {"mode": "baseline-pending", "knownUnhandled": []}
        # With violations
        code = apply_findings(["foo.py:Bar", "baz.py:Qux"], policy, "test-gate")
        self.assertEqual(code, 0)

    def test_baseline_pending_no_violations_returns_zero(self):
        policy = {"mode": "baseline-pending", "knownUnhandled": []}
        code = apply_findings([], policy, "test-gate")
        self.assertEqual(code, 0)

    def test_fail_mode_with_violations_returns_one(self):
        policy = {"mode": "fail", "knownUnhandled": []}
        code = apply_findings(["foo.py:Bar"], policy, "test-gate")
        self.assertEqual(code, 1)

    def test_fail_mode_no_violations_returns_zero(self):
        policy = {"mode": "fail", "knownUnhandled": []}
        code = apply_findings([], policy, "test-gate")
        self.assertEqual(code, 0)

    def test_ratchet_new_violation_returns_one(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["known.py:Known"]}
        # "new.py:New" is NOT in knownUnhandled
        code = apply_findings(["new.py:New"], policy, "test-gate")
        self.assertEqual(code, 1)

    def test_ratchet_known_violation_returns_zero(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["known.py:Known"]}
        # Only known violations present — no stale entries either
        code = apply_findings(["known.py:Known"], policy, "test-gate")
        self.assertEqual(code, 0)

    def test_ratchet_stale_known_returns_one(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["stale.py:Stale"]}
        # No violations at all, but "stale.py:Stale" is in knownUnhandled → stale
        code = apply_findings([], policy, "test-gate")
        self.assertEqual(code, 1)

    def test_report_only_always_returns_zero(self):
        policy = {"mode": "fail", "knownUnhandled": []}
        # Even in fail mode, report_only=True should return 0
        code = apply_findings(["foo.py:Bar"], policy, "test-gate", report_only=True)
        self.assertEqual(code, 0)

    def test_report_only_no_violations_returns_zero(self):
        policy = {"mode": "fail", "knownUnhandled": []}
        code = apply_findings([], policy, "test-gate", report_only=True)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
