"""Self-tests for event_gate_lib — shared utilities for the event consistency gates."""
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import event_gate_lib as lib


class TestLoadPolicy(unittest.TestCase):
    def test_valid_json(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump({"mode": "ratchet", "knownUnhandled": ["a"]}, f)
            fname = f.name
        self.addCleanup(os.unlink, fname)
        policy = lib.load_policy(fname)
        self.assertEqual(policy["mode"], "ratchet")
        self.assertEqual(policy["knownUnhandled"], ["a"])

    def test_missing_file_returns_empty(self):
        self.assertEqual(lib.load_policy("/nonexistent/policy.json"), {})

    def test_bad_json_returns_empty(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            f.write("{ not json")
            fname = f.name
        self.addCleanup(os.unlink, fname)
        self.assertEqual(lib.load_policy(fname), {})


class TestApplyRatchet(unittest.TestCase):
    def _run(self, findings, policy, **kwargs):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = lib.apply_ratchet(findings, policy, "test-gate", **kwargs)
        return rc, buf.getvalue()

    def test_baseline_pending_always_exits_0(self):
        policy = {"mode": "baseline-pending", "knownUnhandled": []}
        rc, _ = self._run(["finding-a", "finding-b"], policy)
        self.assertEqual(rc, 0)

    def test_ratchet_new_finding_fails(self):
        policy = {"mode": "ratchet", "knownUnhandled": []}
        rc, out = self._run(["new-finding"], policy)
        self.assertEqual(rc, 1)
        self.assertIn("[NEW]", out)

    def test_ratchet_known_finding_warns_but_passes(self):
        policy = {"mode": "ratchet", "knownUnhandled": ["known-finding"]}
        rc, out = self._run(["known-finding"], policy)
        self.assertEqual(rc, 0)
        self.assertIn("[known]", out)

    def test_ratchet_stale_entry_fails(self):
        """A knownUnhandled entry that is now compliant must fail (shrink-only)."""
        policy = {"mode": "ratchet", "knownUnhandled": ["stale-entry"]}
        rc, out = self._run([], policy)
        self.assertEqual(rc, 1)
        self.assertIn("[stale]", out)

    def test_report_only_overrides_exit_code(self):
        policy = {"mode": "ratchet", "knownUnhandled": []}
        rc, _ = self._run(["new-finding"], policy, report_only=True)
        self.assertEqual(rc, 0)

    def test_no_policy_defaults_to_ratchet_mode(self):
        rc, _ = self._run(["new-finding"], {})
        self.assertEqual(rc, 1)

    def test_clean_ratchet_exits_0(self):
        policy = {"mode": "ratchet", "knownUnhandled": []}
        rc, _ = self._run([], policy)
        self.assertEqual(rc, 0)


class TestScanPattern(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _write(self, rel, content):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(content)

    def test_finds_pattern_in_file(self):
        self._write("app/foo.py", "x = AIOKafkaConsumer()\n")
        hits = lib.scan_pattern(self.tmp, re.compile(r"AIOKafkaConsumer\s*\("))
        self.assertEqual(len(hits), 1)
        rel, lineno, line = hits[0]
        self.assertIn("AIOKafkaConsumer", line)
        self.assertEqual(lineno, 1)

    def test_no_match_returns_empty(self):
        self._write("app/foo.py", "result = dispatch(session, raw)\n")
        hits = lib.scan_pattern(self.tmp, re.compile(r"AIOKafkaConsumer\s*\("))
        self.assertEqual(hits, [])

    def test_reports_correct_relative_path(self):
        self._write("backend/app/events/consumer.py", "x = AIOKafkaConsumer()\n")
        hits = lib.scan_pattern(self.tmp, re.compile(r"AIOKafkaConsumer\s*\("))
        self.assertEqual(len(hits), 1)
        rel = hits[0][0]
        self.assertIn("consumer.py", rel)

    def test_prunes_pycache_dirs(self):
        self._write("app/__pycache__/foo.py", "AIOKafkaConsumer()")
        hits = lib.scan_pattern(self.tmp, re.compile(r"AIOKafkaConsumer"))
        self.assertEqual(hits, [])

    def test_multiple_matches_in_one_file(self):
        self._write("app/broken.py", "a = AIOKafkaConsumer()\nb = AIOKafkaConsumer()\n")
        hits = lib.scan_pattern(self.tmp, re.compile(r"AIOKafkaConsumer\s*\("))
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0][1], 1)
        self.assertEqual(hits[1][1], 2)
