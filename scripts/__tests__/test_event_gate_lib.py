"""Self-tests for event_gate_lib.py — shared ratchet logic."""
import io
import sys
import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import event_gate_lib as lib


class LoadPolicyTests(unittest.TestCase):
    def test_missing_file_returns_baseline_pending(self):
        policy = lib.load_policy("/nonexistent/path", "outbox")
        self.assertEqual(policy["mode"], "baseline-pending")
        self.assertEqual(policy["knownUnhandled"], [])

    def test_loads_json_policy(self):
        import tempfile, json
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "governance"))
            p = os.path.join(tmp, "governance", "outbox-policy.json")
            with open(p, "w") as f:
                json.dump({"mode": "ratchet", "knownUnhandled": ["a:1"]}, f)
            policy = lib.load_policy(tmp, "outbox")
            self.assertEqual(policy["mode"], "ratchet")
            self.assertEqual(policy["knownUnhandled"], ["a:1"])


class IsBaselinePendingTests(unittest.TestCase):
    def test_baseline_pending_mode(self):
        self.assertTrue(lib.is_baseline_pending({"mode": "baseline-pending"}))

    def test_ratchet_mode(self):
        self.assertFalse(lib.is_baseline_pending({"mode": "ratchet"}))

    def test_missing_mode_defaults_to_baseline_pending(self):
        self.assertTrue(lib.is_baseline_pending({}))


class ApplyRatchetTests(unittest.TestCase):
    def test_baseline_pending_exits_0_on_new_violation(self):
        rc = lib.apply_ratchet(["a.py:1"], {"mode": "baseline-pending", "knownUnhandled": []}, "gate-test")
        self.assertEqual(rc, 0, "baseline-pending must exit 0 even with new violations")

    def test_baseline_pending_exits_0_on_no_violations(self):
        rc = lib.apply_ratchet([], {"mode": "baseline-pending", "knownUnhandled": []}, "gate-test")
        self.assertEqual(rc, 0)

    def test_ratchet_exits_1_on_new_violation(self):
        rc = lib.apply_ratchet(["a.py:1"], {"mode": "ratchet", "knownUnhandled": []}, "gate-test")
        self.assertEqual(rc, 1, "new violation in ratchet mode must exit 1")

    def test_ratchet_exits_0_on_clean(self):
        rc = lib.apply_ratchet([], {"mode": "ratchet", "knownUnhandled": []}, "gate-test")
        self.assertEqual(rc, 0)

    def test_ratchet_known_inherited_does_not_fail(self):
        rc = lib.apply_ratchet(["a.py:1"], {"mode": "ratchet", "knownUnhandled": ["a.py:1"]}, "gate-test")
        self.assertEqual(rc, 0, "inherited debt in knownUnhandled must not fail")

    def test_stale_known_unhandled_fails_in_ratchet(self):
        rc = lib.apply_ratchet([], {"mode": "ratchet", "knownUnhandled": ["a.py:1"]}, "gate-test")
        self.assertEqual(rc, 1, "stale knownUnhandled entry must fail")

    def test_stale_known_unhandled_fails_in_baseline_pending(self):
        # Stale entries are a config error in both modes (fail-closed rule).
        rc = lib.apply_ratchet([], {"mode": "baseline-pending", "knownUnhandled": ["a.py:1"]}, "gate-test")
        self.assertEqual(rc, 1, "stale knownUnhandled is a configuration error in any mode")

    def test_new_violation_plus_known_fails_in_ratchet(self):
        rc = lib.apply_ratchet(
            ["a.py:1", "b.py:2"],
            {"mode": "ratchet", "knownUnhandled": ["a.py:1"]},
            "gate-test",
        )
        self.assertEqual(rc, 1, "new violation alongside inherited debt must still fail")
