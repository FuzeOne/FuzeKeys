"""Tests for scripts/event_gate_lib.py.

Covers load_policy(), is_baseline_pending(), and run_gate() — including that
run_gate() FAILS (exit 1) in ratchet mode when new violations exist.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_event_gate_lib.py' -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from typing import List
from unittest.mock import patch

# Make scripts/ importable regardless of cwd
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SCRIPTS = os.path.join(_REPO_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import event_gate_lib as lib  # noqa: E402


# ---------------------------------------------------------------------------
# load_policy
# ---------------------------------------------------------------------------

class TestLoadPolicy(unittest.TestCase):

    def test_returns_default_when_file_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = lib.load_policy(tmp, "nonexistent-gate")
        self.assertEqual(policy["mode"], "baseline-pending")
        self.assertEqual(policy["knownUnhandled"], [])
        self.assertEqual(policy["version"], 1)

    def test_reads_ratchet_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            gov = os.path.join(tmp, "governance")
            os.makedirs(gov)
            path = os.path.join(gov, "my-gate-policy.json")
            with open(path, "w") as fh:
                json.dump({"version": 1, "mode": "ratchet", "knownUnhandled": ["foo"]}, fh)
            policy = lib.load_policy(tmp, "my-gate")
        self.assertEqual(policy["mode"], "ratchet")
        self.assertEqual(policy["knownUnhandled"], ["foo"])

    def test_reads_baseline_pending_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            gov = os.path.join(tmp, "governance")
            os.makedirs(gov)
            path = os.path.join(gov, "x-policy.json")
            with open(path, "w") as fh:
                json.dump({"version": 1, "mode": "baseline-pending", "knownUnhandled": []}, fh)
            policy = lib.load_policy(tmp, "x")
        self.assertEqual(policy["mode"], "baseline-pending")

    def test_missing_governance_dir_returns_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            # governance/ subdirectory does not exist
            policy = lib.load_policy(tmp, "anything")
        self.assertEqual(policy["mode"], "baseline-pending")


# ---------------------------------------------------------------------------
# is_baseline_pending
# ---------------------------------------------------------------------------

class TestIsBaselinePending(unittest.TestCase):

    def test_true_for_baseline_pending(self):
        self.assertTrue(lib.is_baseline_pending({"mode": "baseline-pending"}))

    def test_false_for_ratchet(self):
        self.assertFalse(lib.is_baseline_pending({"mode": "ratchet"}))

    def test_true_for_missing_mode_key(self):
        self.assertTrue(lib.is_baseline_pending({}))

    def test_true_for_unknown_mode(self):
        self.assertTrue(lib.is_baseline_pending({"mode": "unknown"}))


# ---------------------------------------------------------------------------
# run_gate — baseline-pending: always exits 0 even with findings
# ---------------------------------------------------------------------------

class TestRunGateBaselinePending(unittest.TestCase):

    def _policy(self, tmp: str, mode: str = "baseline-pending") -> None:
        gov = os.path.join(tmp, "governance")
        os.makedirs(gov, exist_ok=True)
        with open(os.path.join(gov, "test-policy.json"), "w") as fh:
            json.dump({"version": 1, "mode": mode, "knownUnhandled": []}, fh)

    def test_exits_0_with_findings_in_baseline_pending(self):
        def scan_with_findings(root: str) -> List[str]:
            return ["violation A", "violation B"]

        with tempfile.TemporaryDirectory() as tmp:
            self._policy(tmp, "baseline-pending")
            with self.assertRaises(SystemExit) as cm:
                lib.run_gate(tmp, "test", scan_with_findings, report_mode=False)
        self.assertEqual(cm.exception.code, 0)

    def test_exits_0_with_no_findings_in_baseline_pending(self):
        def scan_clean(root: str) -> List[str]:
            return []

        with tempfile.TemporaryDirectory() as tmp:
            self._policy(tmp, "baseline-pending")
            with self.assertRaises(SystemExit) as cm:
                lib.run_gate(tmp, "test", scan_clean, report_mode=False)
        self.assertEqual(cm.exception.code, 0)

    def test_report_mode_always_exits_0(self):
        def scan_with_findings(root: str) -> List[str]:
            return ["finding X"]

        with tempfile.TemporaryDirectory() as tmp:
            self._policy(tmp, "ratchet")
            with self.assertRaises(SystemExit) as cm:
                lib.run_gate(tmp, "test", scan_with_findings, report_mode=True)
        self.assertEqual(cm.exception.code, 0)


# ---------------------------------------------------------------------------
# run_gate — ratchet mode: exits 1 on new violations
# ---------------------------------------------------------------------------

class TestRunGateRatchet(unittest.TestCase):

    def _policy(
        self,
        tmp: str,
        known: List[str] | None = None,
    ) -> None:
        gov = os.path.join(tmp, "governance")
        os.makedirs(gov, exist_ok=True)
        with open(os.path.join(gov, "test-policy.json"), "w") as fh:
            json.dump(
                {"version": 1, "mode": "ratchet", "knownUnhandled": known or []},
                fh,
            )

    def test_exits_1_on_new_violation(self):
        def scan(root: str) -> List[str]:
            return ["brand-new violation"]

        with tempfile.TemporaryDirectory() as tmp:
            self._policy(tmp)
            with self.assertRaises(SystemExit) as cm:
                lib.run_gate(tmp, "test", scan, report_mode=False)
        self.assertEqual(cm.exception.code, 1)

    def test_exits_0_when_all_findings_are_known(self):
        finding = "known::SomeClass — missing field"

        def scan(root: str) -> List[str]:
            return [finding]

        with tempfile.TemporaryDirectory() as tmp:
            self._policy(tmp, known=[finding])
            with self.assertRaises(SystemExit) as cm:
                lib.run_gate(tmp, "test", scan, report_mode=False)
        self.assertEqual(cm.exception.code, 0)

    def test_exits_1_on_stale_known_unhandled(self):
        """A finding that was resolved but not removed from knownUnhandled → exit 1."""

        def scan_clean(root: str) -> List[str]:
            return []  # violation is gone

        with tempfile.TemporaryDirectory() as tmp:
            self._policy(tmp, known=["stale entry that no longer fires"])
            with self.assertRaises(SystemExit) as cm:
                lib.run_gate(tmp, "test", scan_clean, report_mode=False)
        self.assertEqual(cm.exception.code, 1)

    def test_exits_0_with_no_findings_and_empty_known(self):
        def scan_clean(root: str) -> List[str]:
            return []

        with tempfile.TemporaryDirectory() as tmp:
            self._policy(tmp)
            with self.assertRaises(SystemExit) as cm:
                lib.run_gate(tmp, "test", scan_clean, report_mode=False)
        self.assertEqual(cm.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
