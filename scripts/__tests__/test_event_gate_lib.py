"""Unit tests for event_gate_lib.py."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

# Make the scripts/ directory importable.
_SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from event_gate_lib import git_tracked_files, is_enforcing, load_policy, rel  # noqa: E402

_DEFAULT = {"mode": "ratchet", "knownUnhandled": []}


class TestLoadPolicy(unittest.TestCase):
    def test_load_policy_absent(self):
        """An absent policy file returns the default and None source."""
        with tempfile.TemporaryDirectory() as tmp:
            policy, source = load_policy(
                os.path.join(tmp, "nonexistent.json"), dict(_DEFAULT)
            )
        self.assertEqual(policy, _DEFAULT)
        self.assertIsNone(source)

    def test_load_policy_present(self):
        """A present policy file is loaded and merged over the default."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "policy.json")
            with open(path, "w") as fh:
                json.dump({"mode": "baseline-pending", "extra": 42}, fh)
            policy, source = load_policy(path, dict(_DEFAULT))
        self.assertEqual(policy["mode"], "baseline-pending")
        self.assertEqual(policy["extra"], 42)
        # Default keys not in the file are preserved from the default.
        self.assertIn("knownUnhandled", policy)
        self.assertEqual(source, os.path.abspath(path))

    def test_load_policy_malformed(self):
        """A malformed JSON file returns the default and '<error>' source."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w") as fh:
                fh.write("{not valid json")
            policy, source = load_policy(path, dict(_DEFAULT))
        self.assertEqual(policy, _DEFAULT)
        self.assertEqual(source, "<error>")


class TestIsEnforcing(unittest.TestCase):
    def test_is_enforcing_ratchet(self):
        self.assertTrue(is_enforcing({"mode": "ratchet"}))

    def test_is_enforcing_baseline_pending(self):
        self.assertFalse(is_enforcing({"mode": "baseline-pending"}))

    def test_is_enforcing_missing_mode_defaults_to_ratchet(self):
        self.assertTrue(is_enforcing({}))


class TestGitTrackedFiles(unittest.TestCase):
    def test_git_tracked_files_fallback(self):
        """Works via os.walk fallback when git is not available / no repo."""
        with tempfile.TemporaryDirectory() as tmp:
            # Create a few files.
            open(os.path.join(tmp, "a.py"), "w").close()
            open(os.path.join(tmp, "b.txt"), "w").close()
            sub = os.path.join(tmp, "sub")
            os.makedirs(sub)
            open(os.path.join(sub, "c.py"), "w").close()
            # Create a file inside a SKIP_DIR — it must NOT appear.
            skip = os.path.join(tmp, "node_modules")
            os.makedirs(skip)
            open(os.path.join(skip, "d.py"), "w").close()

            # Fake a non-git directory by patching PATH to remove git (use a
            # temp dir that doesn't contain it) — but that's brittle.
            # Instead we init a real git repo (tracked files only), which
            # exercises the git path.  The fallback is separately tested below.
            subprocess.run(["git", "init"], cwd=tmp, capture_output=True)
            subprocess.run(["git", "add", "-A"], cwd=tmp, capture_output=True)

            py_files = list(git_tracked_files(tmp, ".py"))

        basenames = {os.path.basename(p) for p in py_files}
        self.assertIn("a.py", basenames)
        self.assertIn("c.py", basenames)
        self.assertNotIn("d.py", basenames, "node_modules must be skipped")
        self.assertNotIn("b.txt", basenames, "non-.py files must be excluded")

    def test_git_tracked_files_non_git_fallback(self):
        """Falls back to os.walk gracefully when the dir is not a git repo."""
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "x.py"), "w").close()
            files = list(git_tracked_files(tmp, ".py"))
        self.assertTrue(any(f.endswith("x.py") for f in files))


class TestRel(unittest.TestCase):
    def test_rel_posix(self):
        import platform

        if platform.system() == "Windows":
            self.skipTest("POSIX only")
        result = rel("/a/b/c/d.py", "/a/b")
        self.assertEqual(result, "c/d.py")

    def test_rel_no_backslashes(self):
        # Even on Windows-style paths the result must have no backslashes.
        r = rel("/a/b/c", "/a")
        self.assertNotIn("\\", r)


if __name__ == "__main__":
    unittest.main()
