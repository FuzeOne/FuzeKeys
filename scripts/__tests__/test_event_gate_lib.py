"""Tests for event_gate_lib.py.

These assert both the happy-path behaviour and the boundary conditions.
Critically: they verify the fail-closed rule — absent policy = strictest posture.
"""
import json
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(os.path.dirname(__file__))))
sys.path.insert(0, os.path.join(REPO, "scripts"))

from event_gate_lib import (  # noqa: E402
    apply_policy,
    read_data_contract,
    read_policy,
    walk_py_files,
)


def _write(d, rel, content):
    p = os.path.join(d, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(content)
    return p


class TestReadPolicy(unittest.TestCase):
    def test_absent_policy_is_fail_mode(self):
        """Absent policy file → mode=fail (fail-closed, strictest posture)."""
        d = tempfile.mkdtemp()
        p = read_policy(d, "some-gate-policy")
        self.assertEqual(p["mode"], "fail")
        self.assertEqual(p["knownUnhandled"], [])

    def test_reads_mode_and_known(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "governance"))
        with open(os.path.join(d, "governance", "my-gate-policy.json"), "w") as fh:
            json.dump({"mode": "ratchet", "knownUnhandled": ["a:b"]}, fh)
        p = read_policy(d, "my-gate-policy")
        self.assertEqual(p["mode"], "ratchet")
        self.assertEqual(p["knownUnhandled"], ["a:b"])

    def test_baseline_pending_mode(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "governance"))
        with open(os.path.join(d, "governance", "gate-policy.json"), "w") as fh:
            json.dump({"mode": "baseline-pending"}, fh)
        p = read_policy(d, "gate-policy")
        self.assertEqual(p["mode"], "baseline-pending")
        self.assertEqual(p["knownUnhandled"], [])

    def test_missing_mode_defaults_to_fail(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "governance"))
        with open(os.path.join(d, "governance", "g-policy.json"), "w") as fh:
            json.dump({"knownUnhandled": []}, fh)
        p = read_policy(d, "g-policy")
        self.assertEqual(p["mode"], "fail")


class TestApplyPolicy(unittest.TestCase):
    def test_no_findings_always_passes(self):
        policy = {"mode": "fail", "knownUnhandled": []}
        code, new, stale = apply_policy([], policy)
        self.assertEqual(code, 0)
        self.assertEqual(new, [])
        self.assertEqual(stale, [])

    def test_fail_mode_fails_on_any_finding(self):
        policy = {"mode": "fail", "knownUnhandled": []}
        code, new, stale = apply_policy(["x:O1:y"], policy)
        self.assertEqual(code, 1)
        self.assertIn("x:O1:y", new)

    def test_baseline_pending_always_passes(self):
        policy = {"mode": "baseline-pending", "knownUnhandled": []}
        code, new, stale = apply_policy(["x:O1:y"], policy)
        self.assertEqual(code, 0)
        self.assertIn("x:O1:y", new)

    def test_report_only_always_passes(self):
        policy = {"mode": "fail", "knownUnhandled": []}
        code, new, stale = apply_policy(["x:O1:y"], policy, report_only=True)
        self.assertEqual(code, 0)

    def test_ratchet_passes_known_finding(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["x:O1:y"]}
        code, new, stale = apply_policy(["x:O1:y"], policy)
        self.assertEqual(code, 0)
        self.assertEqual(new, [])
        self.assertEqual(stale, [])

    def test_ratchet_fails_new_finding(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["x:O1:y"]}
        code, new, stale = apply_policy(["x:O1:y", "z:O1:w"], policy)
        self.assertEqual(code, 1)
        self.assertIn("z:O1:w", new)

    def test_stale_known_entry_causes_fail(self):
        """A finding that is listed as known but no longer present must be removed."""
        policy = {"mode": "ratchet", "knownUnhandled": ["x:O1:y"]}
        code, new, stale = apply_policy([], policy)
        self.assertEqual(code, 1)
        self.assertIn("x:O1:y", stale)


class TestWalkPyFiles(unittest.TestCase):
    def test_finds_py_files(self):
        d = tempfile.mkdtemp()
        _write(d, "a.py", "x = 1\n")
        _write(d, "sub/b.py", "y = 2\n")
        _write(d, "sub/c.txt", "not python\n")
        results = list(walk_py_files(d))
        rels = {r for _, r, _ in results}
        self.assertIn("a.py", rels)
        self.assertIn(os.path.join("sub", "b.py"), rels)
        self.assertNotIn(os.path.join("sub", "c.txt"), rels)

    def test_prunes_node_modules(self):
        d = tempfile.mkdtemp()
        _write(d, "node_modules/x.py", "bad\n")
        _write(d, "good.py", "ok\n")
        results = list(walk_py_files(d))
        rels = {r for _, r, _ in results}
        self.assertNotIn(os.path.join("node_modules", "x.py"), rels)
        self.assertIn("good.py", rels)


class TestReadDataContract(unittest.TestCase):
    def test_absent_returns_none(self):
        d = tempfile.mkdtemp()
        self.assertIsNone(read_data_contract(d))

    def test_reads_root_contract(self):
        d = tempfile.mkdtemp()
        _write(d, "data-contract.json", '{"service": "test"}')
        c = read_data_contract(d)
        self.assertEqual(c["service"], "test")

    def test_reads_fuze_contract(self):
        d = tempfile.mkdtemp()
        _write(d, ".fuze/data-contract.json", '{"service": "nested"}')
        c = read_data_contract(d)
        self.assertEqual(c["service"], "nested")


if __name__ == "__main__":
    unittest.main()
