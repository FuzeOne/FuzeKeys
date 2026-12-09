"""Tests for scripts/event_gate_lib.py.

Verifies policy loading, file discovery, and mode helpers.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_event_gate_lib.py'
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import event_gate_lib as lib  # noqa: E402


class LoadPolicyTests(unittest.TestCase):
    def test_missing_file_returns_baseline_pending_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = lib.load_policy(tmp, "nonexistent-policy.json")
        self.assertEqual(p["mode"], "baseline-pending")
        self.assertEqual(p["knownUnhandled"], [])
        self.assertEqual(p["runtimePaths"], [])

    def test_reads_policy_from_governance_subdir(self):
        with tempfile.TemporaryDirectory() as tmp:
            gov = os.path.join(tmp, "governance")
            os.makedirs(gov)
            path = os.path.join(gov, "test-policy.json")
            with open(path, "w") as f:
                json.dump({"mode": "ratchet", "knownUnhandled": ["a.py:1"]}, f)
            p = lib.load_policy(tmp, "test-policy.json")
        self.assertEqual(p["mode"], "ratchet")
        self.assertEqual(p["knownUnhandled"], ["a.py:1"])

    def test_missing_keys_get_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            gov = os.path.join(tmp, "governance")
            os.makedirs(gov)
            path = os.path.join(gov, "test-policy.json")
            with open(path, "w") as f:
                json.dump({"mode": "ratchet"}, f)
            p = lib.load_policy(tmp, "test-policy.json")
        self.assertEqual(p["knownUnhandled"], [])
        self.assertEqual(p["runtimePaths"], [])


class ModeHelperTests(unittest.TestCase):
    def test_is_ratchet_true_for_ratchet(self):
        self.assertTrue(lib.is_ratchet({"mode": "ratchet"}))

    def test_is_ratchet_false_for_baseline_pending(self):
        self.assertFalse(lib.is_ratchet({"mode": "baseline-pending"}))

    def test_is_ratchet_false_for_absent_mode(self):
        self.assertFalse(lib.is_ratchet({}))

    def test_get_known_unhandled_returns_list(self):
        self.assertEqual(lib.get_known_unhandled({"knownUnhandled": ["x:1"]}), ["x:1"])

    def test_get_known_unhandled_empty_by_default(self):
        self.assertEqual(lib.get_known_unhandled({}), [])


class LsFilesTests(unittest.TestCase):
    def test_finds_files_by_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(os.path.join(tmp, "a.py")).write_text("pass\n")
            Path(os.path.join(tmp, "b.ts")).write_text("export {}\n")
            py = lib.ls_files(tmp, "py")
            ts = lib.ls_files(tmp, "ts")
        self.assertTrue(any(f.endswith("a.py") for f in py))
        self.assertTrue(any(f.endswith("b.ts") for f in ts))

    def test_excludes_prune_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            prune = os.path.join(tmp, "node_modules")
            os.makedirs(prune)
            Path(os.path.join(prune, "bad.py")).write_text("pass\n")
            files = lib.ls_files(tmp, "py")
        self.assertFalse(any("node_modules" in f for f in files))


class RelTests(unittest.TestCase):
    def test_returns_relative_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            full = os.path.join(tmp, "sub", "file.py")
            self.assertEqual(lib.rel(tmp, full), os.path.join("sub", "file.py"))
