#!/usr/bin/env python3
"""Self-tests for event_gate_lib.py.

Each test asserts the library behaves correctly on ratchet / baseline-pending /
stale-baseline scenarios. The gate functions are exercised via the concrete gate
implementations, so the shared-lib tests focus on run_gate() directly.
"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import event_gate_lib as lib  # noqa: E402

GATE = "test-gate"


def mk_finding(path="app/foo.py", line=10, text="bad_line()", detail="a violation"):
    return lib.Finding(path=path, line=line, text=text, detail=detail)


def run(findings, policy, report_only=False):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = lib.run_gate(GATE, findings, policy, report_only=report_only)
    return rc, buf.getvalue()


class TestBaselinePending(unittest.TestCase):
    def test_no_findings_exits_zero(self):
        rc, out = run([], {"mode": "baseline-pending", "knownUnhandled": []})
        self.assertEqual(0, rc)
        self.assertIn("clean", out)

    def test_findings_exit_zero_in_baseline_pending(self):
        f = mk_finding()
        rc, out = run([f], {"mode": "baseline-pending", "knownUnhandled": []})
        self.assertEqual(0, rc)
        self.assertIn("::warning", out)
        self.assertIn("baseline-pending", out)

    def test_suggested_baseline_printed(self):
        f = mk_finding(path="app/foo.py", line=5)
        rc, out = run([f], {"mode": "baseline-pending", "knownUnhandled": []})
        self.assertEqual(0, rc)
        self.assertIn("app/foo.py:5", out)


class TestRatchet(unittest.TestCase):
    def test_new_offender_fails(self):
        f = mk_finding(path="app/bad.py", line=3)
        rc, out = run([f], {"mode": "ratchet", "knownUnhandled": []})
        self.assertEqual(1, rc)
        self.assertIn("::error", out)
        self.assertIn("new-offender", out)
        self.assertIn("FAIL", out)

    def test_known_debt_warns_but_does_not_fail(self):
        f = mk_finding(path="app/old.py", line=7)
        policy = {"mode": "ratchet", "knownUnhandled": ["app/old.py:7"]}
        rc, out = run([f], policy)
        self.assertEqual(0, rc)
        self.assertIn("::warning", out)
        self.assertIn("known-debt", out)
        self.assertNotIn("::error", out)

    def test_stale_baseline_entry_fails(self):
        """An entry in knownUnhandled that has no matching finding must fail — it was cleaned up."""
        policy = {"mode": "ratchet", "knownUnhandled": ["app/fixed.py:9"]}
        rc, out = run([], policy)
        self.assertEqual(1, rc)
        self.assertIn("stale-baseline", out)
        self.assertIn("app/fixed.py:9", out)

    def test_no_findings_no_known_passes(self):
        rc, out = run([], {"mode": "ratchet", "knownUnhandled": []})
        self.assertEqual(0, rc)
        self.assertIn("PASS", out)

    def test_mixed_new_and_known(self):
        f_new = mk_finding(path="app/new.py", line=1)
        f_old = mk_finding(path="app/old.py", line=2)
        policy = {"mode": "ratchet", "knownUnhandled": ["app/old.py:2"]}
        rc, out = run([f_new, f_old], policy)
        self.assertEqual(1, rc)  # new offender causes failure
        self.assertIn("new-offender", out)
        self.assertIn("known-debt", out)


class TestReportOnly(unittest.TestCase):
    def test_report_only_always_exits_zero(self):
        f = mk_finding()
        rc, out = run([f], {"mode": "ratchet", "knownUnhandled": []}, report_only=True)
        self.assertEqual(0, rc)
        self.assertIn("::warning", out)


class TestLoadPolicy(unittest.TestCase):
    def test_missing_file_returns_baseline_pending_default(self):
        tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmpdir)
        policy = lib.load_policy(tmpdir, "test-gate")
        self.assertEqual("baseline-pending", policy.get("mode"))

    def test_valid_policy_loaded(self):
        tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmpdir)
        os.makedirs(os.path.join(tmpdir, "governance"))
        p = {"mode": "ratchet", "knownUnhandled": ["a.py:1"]}
        with open(os.path.join(tmpdir, "governance", "test-gate-policy.json"), "w") as fh:
            json.dump(p, fh)
        loaded = lib.load_policy(tmpdir, "test-gate")
        self.assertEqual("ratchet", loaded["mode"])
        self.assertEqual(["a.py:1"], loaded["knownUnhandled"])

    def test_malformed_json_returns_baseline_pending(self):
        tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmpdir)
        os.makedirs(os.path.join(tmpdir, "governance"))
        with open(os.path.join(tmpdir, "governance", "test-gate-policy.json"), "w") as fh:
            fh.write("{not valid json")
        policy = lib.load_policy(tmpdir, "test-gate")
        self.assertEqual("baseline-pending", policy.get("mode"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
