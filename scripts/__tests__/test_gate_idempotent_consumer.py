"""Tests for scripts/gate_idempotent_consumer.py.

These deliberately assert that the gate FAILS on a violation, not only that
it passes on a clean tree. A gate is only worth its runtime if it is known to
fire.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_idempotent_consumer.py'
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
        timeout=180,
    )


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

    def policy(self, **fields) -> None:
        gov = os.path.join(self.root, "governance")
        os.makedirs(gov, exist_ok=True)
        with open(os.path.join(gov, "idempotent-consumer-policy.json"), "w") as f:
            json.dump(fields, f)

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


class TestConsumerGateFires(unittest.TestCase):
    """Gate must FAIL on raw consumer usage in ratchet mode."""

    def test_aiokafka_consumer_fails_in_ratchet(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet")
            repo.write("backend/app/worker.py",
                       "from aiokafka import AIOKafkaConsumer\n"
                       "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("::error", result.stdout)

    def test_kafka_consumer_fails_in_ratchet(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet")
            repo.write("backend/app/worker.py",
                       "from kafka import KafkaConsumer\n"
                       "c = KafkaConsumer('my-topic', bootstrap_servers='kafka:9092')\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("::error", result.stdout)

    def test_consumer_run_fails_in_ratchet(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet")
            repo.write("backend/app/worker.py",
                       "async def main(consumer):\n"
                       "    await consumer.run()\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)


class TestConsumerGatePasses(unittest.TestCase):
    """Gate must PASS on clean code."""

    def test_no_violations_passes(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet")
            repo.write("backend/app/consumer.py", "# dispatcher only\nx = 1\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_baseline_pending_warns_but_does_not_fail(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="baseline-pending")
            repo.write("backend/app/worker.py",
                       "from aiokafka import AIOKafkaConsumer\n"
                       "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("::warning", result.stdout)

    def test_exempt_runtime_path_is_not_flagged(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet", runtimePaths=["backend/app/events/runtime.py"])
            repo.write("backend/app/events/runtime.py",
                       "from aiokafka import AIOKafkaConsumer\n"
                       "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_known_unhandled_entry_warns_not_fails(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet", knownUnhandled=["backend/app/worker.py:2"])
            repo.write("backend/app/worker.py",
                       "from aiokafka import AIOKafkaConsumer\n"
                       "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("::warning", result.stdout)

    def test_report_flag_always_exits_zero(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet")
            repo.write("backend/app/worker.py",
                       "from aiokafka import AIOKafkaConsumer\n"
                       "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n")
            repo.commit()
            result = run_gate(repo.root, "--report")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class TestConsumerResolvedEntry(unittest.TestCase):
    """A knownUnhandled entry that is now gone must FAIL (encourages cleanup)."""

    def test_resolved_known_entry_fails(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet", knownUnhandled=["backend/app/gone.py:3"])
            repo.write("backend/app/clean.py", "x = 1\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("::error", result.stdout)
        self.assertIn("gone.py:3", result.stdout)


if __name__ == "__main__":
    unittest.main()
