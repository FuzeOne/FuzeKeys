"""Tests for scripts/gate_idempotent_consumer.py.

Asserts the gate FAILS on a raw consumer instantiation (ratchet mode), not
merely that it passes on a clean tree. A gate that is only shown to pass
clean trees has never been shown to work.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_idempotent_consumer.py' -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GATE = os.path.join(REPO_ROOT, "scripts", "gate_idempotent_consumer.py")


def run_gate(root: str, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, GATE, root, *flags],
        capture_output=True,
        text=True,
        timeout=120,
    )


class SyntheticRepo:
    """A throwaway git repo — the gate walks git ls-files."""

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


RATCHET_POLICY = json.dumps({
    "mode": "ratchet",
    "floor": 0,
    "runtimePaths": [],
    "knownUnhandled": [],
})

BASELINE_POLICY = json.dumps({
    "mode": "baseline-pending",
    "floor": 0,
    "runtimePaths": [],
    "knownUnhandled": [],
})


class TestCleanRepo(unittest.TestCase):
    """No consumer calls → gate passes in all modes."""

    def test_no_consumer_calls_passes_ratchet(self):
        with SyntheticRepo() as repo:
            repo.write("backend/app/main.py", "def handle(): pass\n")
            repo.write("governance/idempotent-consumer-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_no_consumer_calls_passes_baseline(self):
        with SyntheticRepo() as repo:
            repo.write("backend/app/main.py", "def handle(): pass\n")
            repo.write("governance/idempotent-consumer-policy.json", BASELINE_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class TestAIOKafkaConsumerViolation(unittest.TestCase):
    """AIOKafkaConsumer( outside runtimePaths → gate FAILS in ratchet mode."""

    def test_aiokafka_consumer_fails_in_ratchet(self):
        """CRITICAL: gate must FAIL when AIOKafkaConsumer( is used directly."""
        with SyntheticRepo() as repo:
            repo.write("backend/app/consumer.py", (
                "from aiokafka import AIOKafkaConsumer\n"
                "\n"
                "async def start_consumer():\n"
                "    consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n"
                "    await consumer.start()\n"
            ))
            repo.write("governance/idempotent-consumer-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertNotEqual(result.returncode, 0,
                            "gate must FAIL when AIOKafkaConsumer( is used directly")

    def test_kafka_consumer_fails_in_ratchet(self):
        """Gate must FAIL when KafkaConsumer( is used directly."""
        with SyntheticRepo() as repo:
            repo.write("backend/app/consumer.py", (
                "from kafka import KafkaConsumer\n"
                "\n"
                "def start_consumer():\n"
                "    consumer = KafkaConsumer('topic', bootstrap_servers='kafka:9092')\n"
                "    for msg in consumer:\n"
                "        process(msg)\n"
            ))
            repo.write("governance/idempotent-consumer-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertNotEqual(result.returncode, 0,
                            "gate must FAIL when KafkaConsumer( is used directly")

    def test_consumer_run_fails_in_ratchet(self):
        """Gate must FAIL when consumer.run( is used directly."""
        with SyntheticRepo() as repo:
            repo.write("backend/app/worker.py", (
                "async def main():\n"
                "    await consumer.run(handler)\n"
            ))
            repo.write("governance/idempotent-consumer-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertNotEqual(result.returncode, 0,
                            "gate must FAIL when consumer.run( is used directly")

    def test_consumer_call_in_baseline_pending_exits_0(self):
        """In baseline-pending mode, violations emit warnings but exit 0."""
        with SyntheticRepo() as repo:
            repo.write("backend/app/consumer.py", (
                "from aiokafka import AIOKafkaConsumer\n"
                "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n"
            ))
            repo.write("governance/idempotent-consumer-policy.json", BASELINE_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0,
                         "baseline-pending must exit 0 even with findings")


class TestExemptRuntimePath(unittest.TestCase):
    """Consumer call in a declared runtimePath → gate passes."""

    def test_consumer_in_runtime_path_passes(self):
        policy_with_runtime = json.dumps({
            "mode": "ratchet",
            "floor": 0,
            "runtimePaths": ["backend/app/events/runtime.py"],
            "knownUnhandled": [],
        })
        with SyntheticRepo() as repo:
            repo.write("backend/app/events/runtime.py", (
                "from aiokafka import AIOKafkaConsumer\n"
                "# This IS the shared consumer runtime — exempt by design\n"
                "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n"
            ))
            repo.write("backend/app/main.py", "def handle(): pass\n")
            repo.write("governance/idempotent-consumer-policy.json", policy_with_runtime)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0,
                         "consumer call in declared runtimePath must not be flagged")

    def test_consumer_outside_runtime_path_still_fails(self):
        """Only the declared path is exempt; other files are still checked."""
        policy_with_runtime = json.dumps({
            "mode": "ratchet",
            "floor": 0,
            "runtimePaths": ["backend/app/events/runtime.py"],
            "knownUnhandled": [],
        })
        with SyntheticRepo() as repo:
            repo.write("backend/app/events/runtime.py", (
                "# Exempt runtime\n"
                "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n"
            ))
            repo.write("backend/app/worker.py", (
                "# NOT the runtime — must be flagged\n"
                "c = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n"
            ))
            repo.write("governance/idempotent-consumer-policy.json", policy_with_runtime)
            repo.commit()
            result = run_gate(repo.root)
        self.assertNotEqual(result.returncode, 0,
                            "consumer call outside runtimePath must still be flagged")

    def test_report_always_exits_0(self):
        """--report always exits 0, even with violations."""
        with SyntheticRepo() as repo:
            repo.write("backend/app/consumer.py",
                       "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n")
            repo.write("governance/idempotent-consumer-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root, "--report")
        self.assertEqual(result.returncode, 0, "--report must always exit 0")


if __name__ == "__main__":
    unittest.main()
