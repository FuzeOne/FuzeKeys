#!/usr/bin/env python3
"""Self-tests for event_gate_lib.py.

These tests assert the library functions behave correctly, including
demonstrating detection capability (FIRE tests) not just happy paths.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

# Load event_gate_lib from sibling scripts/ directory
_LIB_PATH = Path(__file__).resolve().parents[1] / "event_gate_lib.py"
_SPEC = importlib.util.spec_from_file_location("event_gate_lib", _LIB_PATH)
_LIB = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(_LIB)

candidate_files = _LIB.candidate_files
read_file = _LIB.read_file
lines_matching = _LIB.lines_matching
load_policy = _LIB.load_policy


class TestCandidateFiles(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="egl-test-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _write(self, rel: str, content: str = "") -> str:
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(content)
        return p

    def test_returns_python_files(self):
        self._write("app/main.py", "# hello")
        self._write("app/utils.py", "# utils")
        found = candidate_files(self.root, [".py"])
        relpaths = {os.path.relpath(f, self.root).replace("\\", "/") for f in found}
        self.assertIn("app/main.py", relpaths)
        self.assertIn("app/utils.py", relpaths)

    def test_returns_typescript_files(self):
        self._write("src/index.ts", "export {};")
        self._write("src/types.ts", "export type A = string;")
        found = candidate_files(self.root, [".ts"])
        relpaths = {os.path.relpath(f, self.root).replace("\\", "/") for f in found}
        self.assertIn("src/index.ts", relpaths)
        self.assertIn("src/types.ts", relpaths)

    def test_prune_dirs_are_excluded(self):
        """FIRE test: files under pruned dirs must not appear."""
        self._write("node_modules/kafka/index.py", "AIOKafkaProducer()")
        self._write("build/output.py", "KafkaConsumer()")
        self._write(".venv/lib/kafka.py", "KafkaProducer()")
        self._write("real_app.py", "# real code")
        found = candidate_files(self.root, [".py"])
        relpaths = {os.path.relpath(f, self.root).replace("\\", "/") for f in found}
        # Pruned dirs must not appear
        self.assertNotIn("node_modules/kafka/index.py", relpaths)
        self.assertNotIn("build/output.py", relpaths)
        self.assertNotIn(".venv/lib/kafka.py", relpaths)
        # Real app must appear
        self.assertIn("real_app.py", relpaths)

    def test_multiple_extensions(self):
        self._write("service.py", "# py")
        self._write("registry.ts", "// ts")
        self._write("readme.md", "# doc")
        found = candidate_files(self.root, [".py", ".ts"])
        relpaths = {os.path.relpath(f, self.root).replace("\\", "/") for f in found}
        self.assertIn("service.py", relpaths)
        self.assertIn("registry.ts", relpaths)
        self.assertNotIn("readme.md", relpaths)


class TestLinesMatching(unittest.TestCase):
    def test_returns_matching_lines_with_lineno(self):
        text = "line one\nAIOKafkaProducer(config)\nline three\nAIOKafkaProducer(other)"
        result = lines_matching(text, r"AIOKafkaProducer\(")
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0][0], 2)
        self.assertIn("AIOKafkaProducer(config)", result[0][1])
        self.assertEqual(result[1][0], 4)

    def test_returns_empty_for_no_match(self):
        text = "import os\nimport sys\nprint('hello')"
        result = lines_matching(text, r"AIOKafkaConsumer\(")
        self.assertEqual(result, [])

    def test_lineno_is_1_based(self):
        """FIRE test: first line must have lineno 1, not 0."""
        text = "KafkaProducer(settings)"
        result = lines_matching(text, r"KafkaProducer\(")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][0], 1, "lineno must be 1-based, not 0-based")

    def test_regex_anchoring(self):
        text = "# AIOKafkaProducer comment\nreal_AIOKafkaProducer(x)"
        result = lines_matching(text, r"AIOKafkaProducer\(")
        # Both lines match — the pattern is not anchored to word boundaries here
        self.assertGreaterEqual(len(result), 1)

    def test_multiline_counts_correctly(self):
        """FIRE test: each matching line counted separately."""
        lines = ["import os"] + [f"AIOKafkaConsumer(cfg{i})" for i in range(5)]
        text = "\n".join(lines)
        result = lines_matching(text, r"AIOKafkaConsumer\(")
        self.assertEqual(len(result), 5)
        # lineno of first match should be 2 (after "import os")
        self.assertEqual(result[0][0], 2)


class TestLoadPolicy(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="egl-policy-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_returns_empty_dict_for_missing_file(self):
        result = load_policy(os.path.join(self.root, "nonexistent.json"))
        self.assertEqual(result, {})

    def test_parses_valid_json_policy(self):
        p = os.path.join(self.root, "policy.json")
        policy_data = {
            "mode": "fail",
            "owner": "@test",
            "allowedProducerPaths": ["src/relay/"],
        }
        with open(p, "w") as fh:
            json.dump(policy_data, fh)
        result = load_policy(p)
        self.assertEqual(result["mode"], "fail")
        self.assertEqual(result["owner"], "@test")
        self.assertEqual(result["allowedProducerPaths"], ["src/relay/"])

    def test_returns_empty_dict_for_malformed_json(self):
        """FIRE test: a broken policy file must not silently grant permissions."""
        p = os.path.join(self.root, "bad.json")
        with open(p, "w") as fh:
            fh.write("{ this is not valid json }")
        result = load_policy(p)
        self.assertEqual(result, {})

    def test_registry_null_values_preserved(self):
        p = os.path.join(self.root, "event-policy.json")
        policy_data = {"registry": {"ts": None, "python": None}}
        with open(p, "w") as fh:
            json.dump(policy_data, fh)
        result = load_policy(p)
        self.assertIsNone(result["registry"]["ts"])
        self.assertIsNone(result["registry"]["python"])


class TestReadFile(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="egl-read-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_reads_existing_file(self):
        p = os.path.join(self.root, "test.py")
        with open(p, "w") as fh:
            fh.write("hello world")
        self.assertEqual(read_file(p), "hello world")

    def test_returns_empty_string_for_missing_file(self):
        result = read_file(os.path.join(self.root, "ghost.py"))
        self.assertEqual(result, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
