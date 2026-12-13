#!/usr/bin/env python3
"""Self-tests for event_gate_lib.

Asserts the library correctly loads policies, identifies modes, and applies
the ratchet logic. Every case that matters for security (fail-closed on missing
policy, new violations blocked in ratchet mode, stale knownUnhandled blocked)
has its own test.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import event_gate_lib as lib  # noqa: E402


class LoadPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _write(self, name, data):
        p = os.path.join(self.tmp, name)
        with open(p, "w") as f:
            json.dump(data, f)
        return p

    def test_missing_file_returns_strict_default(self):
        p = os.path.join(self.tmp, "nonexistent.json")
        policy = lib.load_policy(p)
        self.assertEqual(policy["mode"], "ratchet")
        self.assertEqual(policy["knownUnhandled"], [])

    def test_valid_policy_loaded(self):
        p = self._write("policy.json", {"mode": "baseline-pending", "knownUnhandled": ["a", "b"]})
        policy = lib.load_policy(p)
        self.assertEqual(policy["mode"], "baseline-pending")
        self.assertEqual(policy["knownUnhandled"], ["a", "b"])

    def test_malformed_json_returns_strict_default(self):
        p = os.path.join(self.tmp, "bad.json")
        with open(p, "w") as f:
            f.write("{not valid json")
        policy = lib.load_policy(p)
        self.assertEqual(policy["mode"], "ratchet")

    def test_non_dict_json_returns_strict_default(self):
        p = self._write("array.json", ["not", "a", "dict"])
        policy = lib.load_policy(p)
        self.assertEqual(policy["mode"], "ratchet")


class IsBaselinePendingTests(unittest.TestCase):
    def test_baseline_pending_true(self):
        self.assertTrue(lib.is_baseline_pending({"mode": "baseline-pending"}))

    def test_ratchet_false(self):
        self.assertFalse(lib.is_baseline_pending({"mode": "ratchet"}))

    def test_missing_mode_false(self):
        self.assertFalse(lib.is_baseline_pending({}))


class ApplyRatchetTests(unittest.TestCase):
    def test_new_violation_flagged(self):
        new_v, stale, still = lib.apply_ratchet(["a", "b"], {"knownUnhandled": []})
        self.assertEqual(sorted(new_v), ["a", "b"])
        self.assertEqual(stale, [])
        self.assertEqual(still, [])

    def test_known_violation_not_new(self):
        new_v, stale, still = lib.apply_ratchet(["a"], {"knownUnhandled": ["a"]})
        self.assertEqual(new_v, [])
        self.assertEqual(stale, [])
        self.assertEqual(still, ["a"])

    def test_stale_known_detected(self):
        new_v, stale, still = lib.apply_ratchet([], {"knownUnhandled": ["old"]})
        self.assertEqual(new_v, [])
        self.assertEqual(stale, ["old"])
        self.assertEqual(still, [])

    def test_mixed(self):
        findings = ["new_one", "known_one"]
        policy = {"knownUnhandled": ["known_one", "gone_now"]}
        new_v, stale, still = lib.apply_ratchet(findings, policy)
        self.assertIn("new_one", new_v)
        self.assertNotIn("known_one", new_v)
        self.assertIn("gone_now", stale)
        self.assertIn("known_one", still)


class ReportAndExitTests(unittest.TestCase):
    def test_baseline_pending_always_zero(self):
        policy = {"mode": "baseline-pending", "knownUnhandled": []}
        rc = lib.report_and_exit(["violation"], policy, "test-gate")
        self.assertEqual(rc, 0)

    def test_report_mode_always_zero(self):
        policy = {"mode": "ratchet", "knownUnhandled": []}
        rc = lib.report_and_exit(["violation"], policy, "test-gate", report_mode=True)
        self.assertEqual(rc, 0)

    def test_ratchet_new_violation_fails(self):
        policy = {"mode": "ratchet", "knownUnhandled": []}
        rc = lib.report_and_exit(["new_violation"], policy, "test-gate")
        self.assertEqual(rc, 1)

    def test_ratchet_stale_known_fails(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["was_violation_now_gone"]}
        rc = lib.report_and_exit([], policy, "test-gate")
        self.assertEqual(rc, 1)

    def test_ratchet_still_known_passes(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["known"]}
        rc = lib.report_and_exit(["known"], policy, "test-gate")
        self.assertEqual(rc, 0)

    def test_ratchet_clean_passes(self):
        policy = {"mode": "ratchet", "knownUnhandled": []}
        rc = lib.report_and_exit([], policy, "test-gate")
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
