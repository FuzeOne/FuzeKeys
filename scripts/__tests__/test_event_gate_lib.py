"""Tests for scripts/event_gate_lib.py.

Asserts the shared library behaves correctly in both baseline-pending and
ratchet modes, including fail-on-new-finding and fail-on-stale-known.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_event_gate_lib.py' -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

from event_gate_lib import Finding, apply_policy, load_policy, scan_py_sources


class SyntheticRepo:
    """A throwaway git repo — lib uses git ls-files."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        subprocess.run(["git", "init", "-q", self.root], check=True)

    def write(self, rel: str, content: str) -> None:
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def commit(self) -> None:
        subprocess.run(["git", "-C", self.root, "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", self.root, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "fixture"],
            check=True,
        )

    def __enter__(self) -> "SyntheticRepo":
        return self

    def __exit__(self, *exc) -> None:
        self._tmp.cleanup()


class TestLoadPolicy(unittest.TestCase):
    def test_returns_baseline_pending_when_file_present(self):
        with SyntheticRepo() as repo:
            policy = {
                "mode": "baseline-pending",
                "floor": 0,
                "knownUnhandled": [],
            }
            repo.write("governance/test-gate-policy.json", json.dumps(policy))
            repo.commit()
            result = load_policy("test-gate-policy", repo.root)
        self.assertEqual(result["mode"], "baseline-pending")
        self.assertEqual(result["knownUnhandled"], [])

    def test_returns_fail_closed_defaults_when_file_missing(self):
        with SyntheticRepo() as repo:
            repo.write("src/app.py", "x = 1\n")
            repo.commit()
            result = load_policy("nonexistent-gate-policy", repo.root)
        self.assertEqual(result["mode"], "ratchet")
        self.assertEqual(result["knownUnhandled"], [])

    def test_fills_missing_keys_with_safe_defaults(self):
        with SyntheticRepo() as repo:
            # Policy file with minimal keys only
            policy = {"mode": "ratchet"}
            repo.write("governance/minimal-policy.json", json.dumps(policy))
            repo.commit()
            result = load_policy("minimal-policy", repo.root)
        self.assertEqual(result["mode"], "ratchet")
        self.assertIn("knownUnhandled", result)
        self.assertIn("runtimePaths", result)


class TestScanPySources(unittest.TestCase):
    def test_returns_tracked_python_files(self):
        with SyntheticRepo() as repo:
            repo.write("backend/app/main.py", "x = 1\n")
            repo.write("backend/app/helpers.py", "y = 2\n")
            repo.commit()
            files = scan_py_sources(repo.root)
        self.assertIn("backend/app/main.py", files)
        self.assertIn("backend/app/helpers.py", files)

    def test_excludes_test_files_when_flag_set(self):
        with SyntheticRepo() as repo:
            repo.write("backend/app/main.py", "x = 1\n")
            repo.write("backend/tests/test_main.py", "def test_x(): pass\n")
            repo.commit()
            files = scan_py_sources(repo.root, exclude_tests=True)
        self.assertIn("backend/app/main.py", files)
        self.assertNotIn("backend/tests/test_main.py", files)

    def test_includes_test_files_when_flag_false(self):
        with SyntheticRepo() as repo:
            repo.write("backend/app/main.py", "x = 1\n")
            repo.write("backend/tests/test_main.py", "def test_x(): pass\n")
            repo.commit()
            files = scan_py_sources(repo.root, exclude_tests=False)
        self.assertIn("backend/tests/test_main.py", files)

    def test_excludes_modules_submodule_directory(self):
        with SyntheticRepo() as repo:
            repo.write("backend/app/main.py", "x = 1\n")
            repo.write("modules/somelib/lib.py", "z = 3\n")
            repo.commit()
            files = scan_py_sources(repo.root)
        self.assertIn("backend/app/main.py", files)
        self.assertNotIn("modules/somelib/lib.py", files)


class TestApplyPolicy(unittest.TestCase):
    def test_baseline_pending_exits_0_even_with_findings(self):
        policy = {
            "mode": "baseline-pending",
            "floor": 0,
            "knownUnhandled": [],
        }
        findings = [Finding("src/foo.py", 10, "some violation")]
        code = apply_policy(findings, policy, "test-gate", report_only=False)
        self.assertEqual(code, 0)

    def test_baseline_pending_exits_0_with_no_findings(self):
        policy = {
            "mode": "baseline-pending",
            "floor": 0,
            "knownUnhandled": [],
        }
        code = apply_policy([], policy, "test-gate", report_only=False)
        self.assertEqual(code, 0)

    def test_ratchet_exits_1_with_new_findings(self):
        policy = {
            "mode": "ratchet",
            "floor": 0,
            "knownUnhandled": [],
        }
        findings = [Finding("src/foo.py", 10, "some violation")]
        code = apply_policy(findings, policy, "test-gate", report_only=False)
        self.assertEqual(code, 1)

    def test_ratchet_exits_0_when_finding_is_known(self):
        policy = {
            "mode": "ratchet",
            "floor": 0,
            "knownUnhandled": ["src/foo.py:10"],
        }
        findings = [Finding("src/foo.py", 10, "some violation")]
        code = apply_policy(findings, policy, "test-gate", report_only=False)
        self.assertEqual(code, 0)

    def test_ratchet_exits_1_on_stale_known_unhandled(self):
        policy = {
            "mode": "ratchet",
            "floor": 0,
            "knownUnhandled": ["src/foo.py:10"],
        }
        # No actual findings — the known entry is now clean (stale)
        code = apply_policy([], policy, "test-gate", report_only=False)
        self.assertEqual(code, 1)

    def test_report_only_always_exits_0(self):
        policy = {
            "mode": "ratchet",
            "floor": 0,
            "knownUnhandled": [],
        }
        findings = [Finding("src/foo.py", 10, "violation")]
        code = apply_policy(findings, policy, "test-gate", report_only=True)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
