"""Tests for scripts/event_gate_lib.py.

These assert the library's core behaviour: policy loading, file discovery,
mode helpers, and path helpers. A gate is only worth its runtime if it is
known to fire; a library is only useful if its helpers are correct.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_event_gate_lib.py'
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
import event_gate_lib as lib


class SyntheticRepo:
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
    def test_missing_policy_file_returns_baseline_pending_defaults(self):
        with tempfile.TemporaryDirectory() as root:
            policy = lib.load_policy(root, "outbox-policy.json")
        self.assertEqual(policy["mode"], "baseline-pending")
        self.assertEqual(policy["knownUnhandled"], [])
        self.assertEqual(policy["runtimePaths"], [])

    def test_existing_policy_file_is_parsed(self):
        with tempfile.TemporaryDirectory() as root:
            gov = os.path.join(root, "governance")
            os.makedirs(gov)
            with open(os.path.join(gov, "outbox-policy.json"), "w") as f:
                json.dump({"mode": "ratchet", "knownUnhandled": ["a.py:1"]}, f)
            policy = lib.load_policy(root, "outbox-policy.json")
        self.assertEqual(policy["mode"], "ratchet")
        self.assertEqual(policy["knownUnhandled"], ["a.py:1"])

    def test_missing_keys_in_policy_are_defaulted(self):
        with tempfile.TemporaryDirectory() as root:
            gov = os.path.join(root, "governance")
            os.makedirs(gov)
            with open(os.path.join(gov, "outbox-policy.json"), "w") as f:
                json.dump({"mode": "ratchet"}, f)
            policy = lib.load_policy(root, "outbox-policy.json")
        self.assertEqual(policy["knownUnhandled"], [])
        self.assertEqual(policy["runtimePaths"], [])


class TestModeHelpers(unittest.TestCase):
    def test_is_ratchet_true_for_ratchet_mode(self):
        self.assertTrue(lib.is_ratchet({"mode": "ratchet"}))

    def test_is_ratchet_false_for_baseline_pending(self):
        self.assertFalse(lib.is_ratchet({"mode": "baseline-pending"}))

    def test_is_ratchet_false_for_missing_mode(self):
        self.assertFalse(lib.is_ratchet({}))


class TestGetKnownUnhandled(unittest.TestCase):
    def test_returns_list_from_policy(self):
        result = lib.get_known_unhandled({"knownUnhandled": ["a:1", "b:2"]})
        self.assertEqual(result, ["a:1", "b:2"])

    def test_returns_empty_list_when_absent(self):
        result = lib.get_known_unhandled({})
        self.assertEqual(result, [])


class TestGetRuntimePaths(unittest.TestCase):
    def test_returns_absolute_paths(self):
        with tempfile.TemporaryDirectory() as root:
            policy = {"runtimePaths": ["backend/app/events/runtime.py"]}
            paths = lib.get_runtime_paths(policy, root)
        self.assertEqual(len(paths), 1)
        self.assertTrue(os.path.isabs(paths[0]))

    def test_empty_when_no_runtime_paths(self):
        with tempfile.TemporaryDirectory() as root:
            paths = lib.get_runtime_paths({}, root)
        self.assertEqual(paths, [])


class TestLsFiles(unittest.TestCase):
    def test_finds_py_files_in_git_repo(self):
        with SyntheticRepo() as repo:
            repo.write("app/main.py", "print('hello')\n")
            repo.write("app/util.ts", "export const x = 1\n")
            repo.commit()
            py_files = lib.ls_files(repo.root, "py")
        basenames = [os.path.basename(f) for f in py_files]
        self.assertIn("main.py", basenames)
        self.assertNotIn("util.ts", basenames)

    def test_finds_multiple_extensions(self):
        with SyntheticRepo() as repo:
            repo.write("app/main.py", "x = 1\n")
            repo.write("app/util.ts", "export const x = 1\n")
            repo.commit()
            files = lib.ls_files(repo.root, "py", "ts")
        basenames = [os.path.basename(f) for f in files]
        self.assertIn("main.py", basenames)
        self.assertIn("util.ts", basenames)

    def test_prune_dirs_are_excluded(self):
        with SyntheticRepo() as repo:
            repo.write("node_modules/pkg/index.py", "x = 1\n")
            repo.write("app/main.py", "x = 2\n")
            repo.commit()
            files = lib.ls_files(repo.root, "py")
        paths = [f.replace("\\", "/") for f in files]
        self.assertFalse(any("node_modules" in p for p in paths))


class TestRel(unittest.TestCase):
    def test_returns_relative_path(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "backend", "app.py")
            result = lib.rel(root, path)
        self.assertEqual(result.replace("\\", "/"), "backend/app.py")


if __name__ == "__main__":
    unittest.main()
