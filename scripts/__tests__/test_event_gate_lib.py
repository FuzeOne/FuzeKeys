from __future__ import annotations

import os
import sys
import unittest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS_DIR)
import event_gate_lib as lib


class TestEvaluateRatchet(unittest.TestCase):
    def _ratchet_policy(self, known=None):
        return lib.Policy(
            mode="ratchet",
            known_unhandled=list(known or []),
            non_vacuity_floor=0,
            extra={},
        )

    def test_ratchet_new_violation_fails(self):
        policy = self._ratchet_policy()
        result = lib.evaluate("test-gate", ["new/file.py:1 — something bad"], policy)
        self.assertEqual(result, 1)

    def test_ratchet_stale_known_entry_fails(self):
        policy = self._ratchet_policy(known=["old/file.py:1 — was fixed"])
        result = lib.evaluate("test-gate", [], policy)
        self.assertEqual(result, 1)

    def test_ratchet_known_finding_warns_only(self):
        entry = "known/file.py:1 — still here"
        policy = self._ratchet_policy(known=[entry])
        result = lib.evaluate("test-gate", [entry], policy)
        self.assertEqual(result, 0)

    def test_baseline_pending_always_passes(self):
        policy = lib.Policy(
            mode="baseline-pending",
            known_unhandled=[],
            non_vacuity_floor=0,
            extra={},
        )
        result = lib.evaluate("test-gate", ["some/file.py:1 — a finding"], policy)
        self.assertEqual(result, 0)

    def test_load_policy_defaults_to_baseline_pending(self):
        policy = lib.load_policy("/nonexistent/path/policy.json")
        self.assertEqual(policy.mode, "baseline-pending")


if __name__ == "__main__":
    unittest.main()
