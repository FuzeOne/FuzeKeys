"""Tests for scripts/gate_outbox.py.

Asserts the gate FAILS on a direct producer call outside the outbox relay.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GATE = os.path.join(REPO_ROOT, "scripts", "gate_outbox.py")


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

    def policy(self, mode: str = "baseline-pending", outbox_paths: list | None = None,
               known: list | None = None) -> None:
        gov = os.path.join(self.root, "governance")
        os.makedirs(gov, exist_ok=True)
        with open(os.path.join(gov, "outbox-policy.json"), "w") as f:
            json.dump({
                "mode": mode,
                "outboxPaths": outbox_paths or [],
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


CLEAN_MODULE = "# no producer calls here\ndef do_something(): pass\n"

DIRECT_PRODUCER = """\
from aiokafka import AIOKafkaProducer

async def publish(topic, value):
    producer = AIOKafkaProducer(bootstrap_servers='kafka:9092')
    await producer.send(topic, value)
"""

OUTBOX_RELAY = """\
from aiokafka import AIOKafkaProducer

class OutboxRelay:
    async def _flush(self, entries):
        producer = AIOKafkaProducer(bootstrap_servers='kafka:9092')
        for entry in entries:
            await producer.send(entry.topic, entry.payload)
"""


class TestGateOutboxClean(unittest.TestCase):
    def test_no_producer_calls_passes(self):
        with GitRepo() as repo:
            repo.write("backend/app/service.py", CLEAN_MODULE)
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_producer_inside_outbox_path_passes(self):
        with GitRepo() as repo:
            repo.write("backend/app/outbox/relay.py", OUTBOX_RELAY)
            repo.policy(mode="ratchet", outbox_paths=["backend/app/outbox"])
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_report_always_exits_0(self):
        with GitRepo() as repo:
            repo.write("backend/app/service.py", DIRECT_PRODUCER)
            repo.policy(mode="ratchet")
            repo.commit()
            result = _run(repo.root, "--report")
        self.assertEqual(result.returncode, 0)


class TestGateOutboxViolations(unittest.TestCase):
    def test_direct_producer_outside_outbox_fails_in_ratchet(self):
        """A direct producer call outside the outbox relay must fail in ratchet mode."""
        with GitRepo() as repo:
            repo.write("backend/app/service.py", DIRECT_PRODUCER)
            repo.policy(mode="ratchet")
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(
            result.returncode,
            1,
            "gate must fail on direct producer call outside outbox relay\n"
            + result.stdout,
        )

    def test_direct_producer_passes_in_baseline_pending(self):
        """A direct producer call does NOT fail in baseline-pending mode."""
        with GitRepo() as repo:
            repo.write("backend/app/service.py", DIRECT_PRODUCER)
            repo.policy(mode="baseline-pending")
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_known_violation_passes_in_ratchet(self):
        with GitRepo() as repo:
            repo.write("backend/app/service.py", DIRECT_PRODUCER)
            repo.policy(mode="ratchet", known=["backend/app/service.py"])
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_stale_entry_fails_in_ratchet(self):
        with GitRepo() as repo:
            repo.write("backend/app/service.py", CLEAN_MODULE)
            repo.policy(mode="ratchet", known=["backend/app/service.py"])
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(
            result.returncode,
            1,
            "gate must fail when knownUnhandled lists an entry that is now clean",
        )


if __name__ == "__main__":
    unittest.main()
