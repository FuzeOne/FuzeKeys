"""Tests for scripts/gate_idempotent_consumer.py.

CRITICAL: These tests assert the gate FAILS (exit code 1) when given a planted
raw consumer call in ratchet mode.  A gate that only tests the happy path is
not tested at all.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_idempotent_consumer.py' -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GATE = os.path.join(_REPO_ROOT, "scripts", "gate_idempotent_consumer.py")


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


def _policy(tmp: str, mode: str = "ratchet", runtime_paths=None) -> None:
    gov = os.path.join(tmp, "governance")
    os.makedirs(gov, exist_ok=True)
    with open(os.path.join(gov, "idempotent-consumer-policy.json"), "w") as fh:
        json.dump(
            {
                "version": 1,
                "mode": mode,
                "runtimePaths": runtime_paths or [],
                "knownUnhandled": [],
            },
            fh,
        )


# ---------------------------------------------------------------------------
# CRITICAL: gate must FAIL on a planted violation
# ---------------------------------------------------------------------------

class TestGateFails(unittest.TestCase):

    def test_fails_on_aiokafka_consumer_call(self):
        """Gate must exit 1 when AIOKafkaConsumer is used outside runtimePaths."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "workers", "event_worker.py"),
                "from aiokafka import AIOKafkaConsumer\n"
                "consumer = AIOKafkaConsumer('topic')\n"
                "await consumer.start()\n",
            )
            result = _run(tmp)
        self.assertEqual(
            result.returncode, 1,
            msg=(
                "gate_idempotent_consumer.py must exit 1 when AIOKafkaConsumer is "
                "used outside runtimePaths in ratchet mode.\n"
                f"stdout: {result.stdout}\nstderr: {result.stderr}"
            ),
        )

    def test_fails_on_kafka_consumer_call(self):
        """Gate must exit 1 when KafkaConsumer is used."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "workers", "legacy_worker.py"),
                "from kafka import KafkaConsumer\n"
                "consumer = KafkaConsumer('my-topic', bootstrap_servers='localhost:9092')\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 1,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_fails_on_consumer_run_call(self):
        """Gate must exit 1 when consumer.run() is called outside runtimePaths."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "tasks", "consume.py"),
                "async def start(consumer):\n"
                "    await consumer.run()\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 1,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")


# ---------------------------------------------------------------------------
# Gate must PASS when runtimePaths allows the file
# ---------------------------------------------------------------------------

class TestGatePassesRuntimePaths(unittest.TestCase):

    def test_passes_when_file_is_in_runtime_path(self):
        """Files under a declared runtimePath are exempt."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet", runtime_paths=["runtime/"])
            _write(
                os.path.join(tmp, "runtime", "consumer_runtime.py"),
                "from aiokafka import AIOKafkaConsumer\n"
                "consumer = AIOKafkaConsumer('events')\n"
                "await consumer.start()\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")


# ---------------------------------------------------------------------------
# Gate must PASS on clean input
# ---------------------------------------------------------------------------

class TestGatePasses(unittest.TestCase):

    def test_passes_when_no_consumer_patterns(self):
        """No raw consumer calls → exit 0."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "services", "event_handler.py"),
                "async def handle_event(event):\n"
                "    return await process(event)\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_passes_in_baseline_pending_even_with_violations(self):
        """In baseline-pending mode violations are warnings only → exit 0."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="baseline-pending")
            _write(
                os.path.join(tmp, "workers", "bad.py"),
                "from aiokafka import AIOKafkaConsumer\n"
                "consumer = AIOKafkaConsumer('topic')\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_report_mode_exits_0_with_violations(self):
        """--report always exits 0."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "workers", "bad.py"),
                "from aiokafka import AIOKafkaConsumer\n"
                "consumer = AIOKafkaConsumer('topic')\n",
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
                "gate_idempotent_consumer.py produced a false-positive on the FuzeKeys repo.\n"
                f"stdout: {result.stdout}\nstderr: {result.stderr}"
            ),
        )


if __name__ == "__main__":
    unittest.main()
