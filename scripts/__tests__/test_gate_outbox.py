"""Tests for scripts/gate_outbox.py.

CRITICAL: These tests assert the gate FAILS (exit code 1) when given a planted
direct producer call in ratchet mode.  A gate that only tests the happy path is
not tested at all.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_outbox.py' -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GATE = os.path.join(_REPO_ROOT, "scripts", "gate_outbox.py")


def _run(root: str, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, GATE, root, *extra],
        capture_output=True,
        text=True,
        timeout=120,
    )


def _write(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def _policy(tmp: str, mode: str = "ratchet", relay_paths=None) -> None:
    gov = os.path.join(tmp, "governance")
    os.makedirs(gov, exist_ok=True)
    with open(os.path.join(gov, "outbox-policy.json"), "w") as fh:
        json.dump(
            {
                "version": 1,
                "mode": mode,
                "relayPaths": relay_paths or [],
                "knownUnhandled": [],
            },
            fh,
        )


# ---------------------------------------------------------------------------
# CRITICAL: gate must FAIL on a planted violation
# ---------------------------------------------------------------------------

class TestGateFails(unittest.TestCase):

    def test_fails_on_aiokafka_producer_call(self):
        """Gate must exit 1 when AIOKafkaProducer is used outside relayPaths."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "services", "user_service.py"),
                "from aiokafka import AIOKafkaProducer\n"
                "producer = AIOKafkaProducer()\n"
                "await producer.send('user.created', data)\n",
            )
            result = _run(tmp)
        self.assertEqual(
            result.returncode, 1,
            msg=(
                "gate_outbox.py must exit 1 when AIOKafkaProducer is used outside "
                "relayPaths in ratchet mode.\n"
                f"stdout: {result.stdout}\nstderr: {result.stderr}"
            ),
        )

    def test_fails_on_kafka_producer_call(self):
        """Gate must exit 1 when KafkaProducer is used outside relayPaths."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "services", "notifier.py"),
                "from kafka import KafkaProducer\n"
                "p = KafkaProducer(bootstrap_servers='localhost:9092')\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 1,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_fails_on_producer_send_call(self):
        """Gate must exit 1 when producer.send() is called outside relayPaths."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "tasks", "publish.py"),
                "async def publish(producer, msg):\n"
                "    await producer.send('topic', msg)\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 1,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_fails_on_pika_connection(self):
        """Gate must exit 1 when pika.BlockingConnection is used."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "infra", "amqp.py"),
                "import pika\n"
                "conn = pika.BlockingConnection(pika.ConnectionParameters('localhost'))\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 1,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")


# ---------------------------------------------------------------------------
# Gate must PASS when relayPaths allows the file
# ---------------------------------------------------------------------------

class TestGatePassesRelayPaths(unittest.TestCase):

    def test_passes_when_file_is_in_relay_path(self):
        """Files under a declared relayPath are exempt."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet", relay_paths=["relay/"])
            _write(
                os.path.join(tmp, "relay", "outbox_relay.py"),
                "from aiokafka import AIOKafkaProducer\n"
                "producer = AIOKafkaProducer()\n"
                "await producer.send('events', msg)\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")


# ---------------------------------------------------------------------------
# Gate must PASS on clean input
# ---------------------------------------------------------------------------

class TestGatePasses(unittest.TestCase):

    def test_passes_when_no_producer_patterns(self):
        """No producer calls → exit 0."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "services", "user_service.py"),
                "async def create_user(db, user_in):\n"
                "    return await db.create(user_in)\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_passes_in_baseline_pending_even_with_violations(self):
        """In baseline-pending mode violations are warnings only → exit 0."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="baseline-pending")
            _write(
                os.path.join(tmp, "services", "bad.py"),
                "from aiokafka import AIOKafkaProducer\n"
                "producer = AIOKafkaProducer()\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_report_mode_exits_0_with_violations(self):
        """--report always exits 0."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "services", "bad.py"),
                "from aiokafka import AIOKafkaProducer\n"
                "producer = AIOKafkaProducer()\n",
            )
            result = _run(tmp, "--report")
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_fuzekeys_repo_itself_passes(self):
        """Running against the actual FuzeKeys repo must exit 0 (no false-positives)."""
        result = _run(_REPO_ROOT)
        self.assertEqual(
            result.returncode, 0,
            msg=(
                "gate_outbox.py produced a false-positive on the FuzeKeys repo.\n"
                f"stdout: {result.stdout}\nstderr: {result.stderr}"
            ),
        )


if __name__ == "__main__":
    unittest.main()
