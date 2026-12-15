"""Tests for event_gate_lib.py.

DESIGN: Every test below that is about failure asserts the gate FAILS (exit 1) on a
planted condition.  A gate proven only on a clean tree is the exact thing this family
keeps shipping — several gates were `|| true` for months while looking green.
"""
import json
import os
import sys
import tempfile
import shutil
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import event_gate_lib


class TestLoadPolicy(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="egl-")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def _write(self, rel, content):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(content)

    def test_missing_policy_file_returns_baseline_pending(self):
        policy = event_gate_lib.load_policy(self.repo, "some-gate")
        self.assertEqual(policy["mode"], "baseline-pending")
        self.assertEqual(policy["knownUnhandled"], [])

    def test_present_policy_file_is_loaded(self):
        self._write(
            "governance/my-gate-policy.json",
            json.dumps({"mode": "ratchet", "knownUnhandled": ["key1"]}),
        )
        policy = event_gate_lib.load_policy(self.repo, "my-gate")
        self.assertEqual(policy["mode"], "ratchet")
        self.assertIn("key1", policy["knownUnhandled"])


class TestApplyPolicy(unittest.TestCase):

    # ── baseline-pending ──────────────────────────────────────────────────

    def test_baseline_pending_no_findings_exits_zero(self):
        policy = {"mode": "baseline-pending", "knownUnhandled": []}
        rc = event_gate_lib.apply_policy(policy, [], "my-gate")
        self.assertEqual(rc, 0)

    def test_baseline_pending_with_findings_exits_zero(self):
        """baseline-pending must NEVER block — that is its entire purpose."""
        policy = {"mode": "baseline-pending", "knownUnhandled": []}
        findings = [("key1", "some violation")]
        rc = event_gate_lib.apply_policy(policy, findings, "my-gate")
        self.assertEqual(rc, 0)

    # ── ratchet ───────────────────────────────────────────────────────────

    def test_ratchet_new_violation_exits_one(self):
        """A new violation (key not in knownUnhandled) MUST fail in ratchet mode."""
        policy = {"mode": "ratchet", "knownUnhandled": []}
        findings = [("new-key", "this is a new violation")]
        rc = event_gate_lib.apply_policy(policy, findings, "my-gate")
        self.assertEqual(rc, 1)

    def test_ratchet_known_violation_exits_zero(self):
        """An inherited violation (key in knownUnhandled) warns but does not block."""
        policy = {"mode": "ratchet", "knownUnhandled": ["known-key"]}
        findings = [("known-key", "this is an inherited violation")]
        rc = event_gate_lib.apply_policy(policy, findings, "my-gate")
        self.assertEqual(rc, 0)

    def test_ratchet_no_findings_exits_zero(self):
        policy = {"mode": "ratchet", "knownUnhandled": []}
        rc = event_gate_lib.apply_policy(policy, [], "my-gate")
        self.assertEqual(rc, 0)

    # ── stale entries ─────────────────────────────────────────────────────

    def test_stale_entry_fails_in_baseline_pending_mode(self):
        """A knownUnhandled entry that is now compliant must fail in BOTH modes.
        An allowlist that is not kept honest is not an allowlist."""
        policy = {"mode": "baseline-pending", "knownUnhandled": ["stale-key"]}
        # No finding for stale-key → it is compliant → stale → must fail
        rc = event_gate_lib.apply_policy(policy, [], "my-gate")
        self.assertEqual(rc, 1)

    def test_stale_entry_fails_in_ratchet_mode(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["stale-key"]}
        rc = event_gate_lib.apply_policy(policy, [], "my-gate")
        self.assertEqual(rc, 1)

    # ── report mode ───────────────────────────────────────────────────────

    def test_report_mode_always_exits_zero_even_with_violations(self):
        """--report is for human inspection; it must never block CI."""
        policy = {"mode": "ratchet", "knownUnhandled": []}
        findings = [("k1", "desc1"), ("k2", "desc2")]
        rc = event_gate_lib.apply_policy(policy, findings, "my-gate", report_mode=True)
        self.assertEqual(rc, 0)

    def test_report_mode_exits_zero_with_stale_entries(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["stale-key"]}
        rc = event_gate_lib.apply_policy(policy, [], "my-gate", report_mode=True)
        self.assertEqual(rc, 0)

    # ── mixed ─────────────────────────────────────────────────────────────

    def test_ratchet_mixed_new_and_known_fails_on_new(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["known"]}
        findings = [("known", "old debt"), ("new-key", "new violation")]
        rc = event_gate_lib.apply_policy(policy, findings, "my-gate")
        self.assertEqual(rc, 1)

    def test_missing_mode_defaults_to_baseline_pending(self):
        """An absent mode key is the same as baseline-pending — permissive."""
        policy = {}
        findings = [("k", "desc")]
        rc = event_gate_lib.apply_policy(policy, findings, "my-gate")
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
