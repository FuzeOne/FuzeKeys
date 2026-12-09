"""Tests for scripts/gate_idempotent_consumer.py.

ASSERTS THE GATE FAILS ON A VIOLATION — plants a raw AIOKafkaConsumer( call
and verifies the gate exits non-zero in ratchet mode.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_idempotent_consumer.py'
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE = str(REPO_ROOT / "scripts" / "gate_idempotent_consumer.py")


def run_gate(root: str, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, GATE, root, *flags],
        capture_output=True, text=True, timeout=120,
    )


def _policy(tmp: str, mode: str = "ratchet", known: list | None = None,
            runtime_paths: list | None = None) -> None:
    gov = os.path.join(tmp, "governance")
    os.makedirs(gov, exist_ok=True)
    with open(os.path.join(gov, "idempotent-consumer-policy.json"), "w") as f:
        json.dump({
            "mode": mode,
            "knownUnhandled": known or [],
            "runtimePaths": runtime_paths or [],
        }, f)


class VacuousPassTests(unittest.TestCase):
    """Gate passes when no prohibited patterns are present."""

    def test_clean_file_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            Path(os.path.join(tmp, "clean.py")).write_text("print('hello')\n")
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_report_flag_always_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            Path(os.path.join(tmp, "bad.py")).write_text(
                "consumer = AIOKafkaConsumer('topic')\n"
            )
            r = run_gate(tmp, "--report")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_source_files_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 0, r.stderr)


class RatchetModeTests(unittest.TestCase):
    """Gate MUST fail on new violations in ratchet mode."""

    def test_aiokafka_consumer_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            Path(os.path.join(tmp, "bad.py")).write_text(
                "from aiokafka import AIOKafkaConsumer\nconsumer = AIOKafkaConsumer('topic')\n"
            )
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 1,
                         f"AIOKafkaConsumer( should fail in ratchet mode\n{r.stdout}")

    def test_consumer_run_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            Path(os.path.join(tmp, "bad.py")).write_text(
                "await consumer.run(auto_offset_reset='earliest')\n"
            )
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 1,
                         f"consumer.run( should fail in ratchet mode\n{r.stdout}")

    def test_kafka_consumer_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            Path(os.path.join(tmp, "bad.py")).write_text(
                "consumer = kafka.consumer('orders.created')\n"
            )
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 1,
                         f"kafka.consumer( should fail in ratchet mode\n{r.stdout}")

    def test_kafka_consumer_class_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            Path(os.path.join(tmp, "bad.py")).write_text(
                "from kafka import KafkaConsumer\nc = KafkaConsumer('topic')\n"
            )
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 1,
                         f"KafkaConsumer( should fail in ratchet mode\n{r.stdout}")


class BaselinePendingModeTests(unittest.TestCase):
    """Gate exits 0 even with violations in baseline-pending mode."""

    def test_violation_exits_zero_in_baseline_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="baseline-pending")
            Path(os.path.join(tmp, "bad.py")).write_text(
                "consumer = AIOKafkaConsumer('topic')\n"
            )
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 0,
                         f"baseline-pending should not fail\n{r.stdout}\n{r.stderr}")


class RuntimePathExemptionTests(unittest.TestCase):
    """Files in runtimePaths are exempt (they ARE the runtime implementation)."""

    def test_runtime_path_is_exempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet", runtime_paths=["runtime.py"])
            Path(os.path.join(tmp, "runtime.py")).write_text(
                "consumer = AIOKafkaConsumer('topic')\n"
            )
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 0,
                         f"runtime path should be exempt\n{r.stdout}\n{r.stderr}")


class KnownUnhandledTests(unittest.TestCase):
    """knownUnhandled entries warn; resolved entries fail."""

    def test_known_violation_warns_but_does_not_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet", known=["bad.py:1"])
            Path(os.path.join(tmp, "bad.py")).write_text(
                "consumer = AIOKafkaConsumer('topic')\n"
            )
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 0,
                         f"known violation should warn, not fail\n{r.stdout}")

    def test_resolved_known_entry_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet", known=["ghost.py:42"])
            Path(os.path.join(tmp, "clean.py")).write_text("print('ok')\n")
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 1,
                         f"resolved knownUnhandled entry should fail\n{r.stdout}")
