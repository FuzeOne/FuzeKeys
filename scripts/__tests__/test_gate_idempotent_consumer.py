"""Tests for scripts/gate_idempotent_consumer.py.

Asserts the gate FAILS on raw consumer instantiation outside the declared runtime paths.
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


def _run(root: str, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, GATE, root, *flags],
        capture_output=True,
        text=True,
        timeout=60,
    )


class GitRepo:
    """Minimal synthetic git repo."""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        subprocess.run(["git", "init", "-q", self.root], check=True)
        subprocess.run(
            ["git", "-C", self.root, "config", "user.email", "t@t"], check=True
        )
        subprocess.run(
            ["git", "-C", self.root, "config", "user.name", "t"], check=True
        )

    def write(self, rel: str, content: str) -> None:
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def policy(self, mode: str = "baseline-pending", runtime_paths: list | None = None,
               known: list | None = None) -> None:
        gov = os.path.join(self.root, "governance")
        os.makedirs(gov, exist_ok=True)
        with open(os.path.join(gov, "idempotent-consumer-policy.json"), "w") as f:
            json.dump({
                "mode": mode,
                "runtimePaths": runtime_paths or [],
                "knownUnhandled": known or [],
            }, f)

    def commit(self) -> None:
        subprocess.run(["git", "-C", self.root, "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", self.root, "commit", "-qm", "fixture"],
            check=True,
            capture_output=True,
        )

    def __enter__(self) -> "GitRepo":
        return self

    def __exit__(self, *exc) -> None:
        self._tmp.cleanup()


CLEAN_SERVICE = "# no raw consumer\ndef process(): pass\n"

RAW_CONSUMER_OUTSIDE_RUNTIME = """\
from aiokafka import AIOKafkaConsumer

async def run_consumer():
    consumer = AIOKafkaConsumer('my-topic', bootstrap_servers='kafka:9092')
    await consumer.start()
"""

RUNTIME_CONSUMER = """\
from aiokafka import AIOKafkaConsumer

class ConsumerRuntime:
    def __init__(self, topic):
        self._consumer = AIOKafkaConsumer(topic, bootstrap_servers='kafka:9092')

    async def start(self):
        await self._consumer.start()
"""


class TestGateIdempotentConsumerClean(unittest.TestCase):
    def test_no_raw_consumer_passes(self):
        with GitRepo() as repo:
            repo.write("backend/app/service.py", CLEAN_SERVICE)
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_raw_consumer_inside_runtime_path_passes(self):
        """The runtime itself is allowed to instantiate raw consumers."""
        with GitRepo() as repo:
            repo.write("backend/app/events/consumer.py", RUNTIME_CONSUMER)
            repo.policy(mode="ratchet", runtime_paths=["backend/app/events"])
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_report_always_exits_0(self):
        with GitRepo() as repo:
            repo.write("backend/app/worker.py", RAW_CONSUMER_OUTSIDE_RUNTIME)
            repo.policy(mode="ratchet")
            repo.commit()
            result = _run(repo.root, "--report")
        self.assertEqual(result.returncode, 0)


class TestGateIdempotentConsumerViolations(unittest.TestCase):
    def test_raw_consumer_outside_runtime_fails_in_ratchet(self):
        """A raw consumer outside the runtime path must fail in ratchet mode."""
        with GitRepo() as repo:
            repo.write("backend/app/worker.py", RAW_CONSUMER_OUTSIDE_RUNTIME)
            repo.policy(mode="ratchet")
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(
            result.returncode,
            1,
            "gate must fail on raw consumer outside runtimePaths in ratchet mode\n"
            + result.stdout,
        )

    def test_raw_consumer_outside_runtime_passes_in_baseline_pending(self):
        """A raw consumer outside the runtime does NOT fail in baseline-pending mode."""
        with GitRepo() as repo:
            repo.write("backend/app/worker.py", RAW_CONSUMER_OUTSIDE_RUNTIME)
            repo.policy(mode="baseline-pending")
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_known_violation_passes_in_ratchet(self):
        with GitRepo() as repo:
            repo.write("backend/app/worker.py", RAW_CONSUMER_OUTSIDE_RUNTIME)
            repo.policy(mode="ratchet", known=["backend/app/worker.py"])
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_stale_entry_fails_in_ratchet(self):
        with GitRepo() as repo:
            repo.write("backend/app/worker.py", CLEAN_SERVICE)
            repo.policy(mode="ratchet", known=["backend/app/worker.py"])
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(
            result.returncode,
            1,
            "gate must fail when knownUnhandled lists a file that is now clean",
        )


if __name__ == "__main__":
    unittest.main()
