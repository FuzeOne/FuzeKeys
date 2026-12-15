#!/usr/bin/env python3
"""Self-tests for gate_idempotent_consumer.py.

Each test asserts the gate FAILS on a planted violation.
"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gate_idempotent_consumer as g  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="gate-ic-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        os.makedirs(os.path.join(self.root, "governance"), exist_ok=True)
        os.makedirs(os.path.join(self.root, "app"), exist_ok=True)

    def write(self, rel, content):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)

    def policy(self, mode="ratchet", known=None, allowed=None):
        p = {"mode": mode, "knownUnhandled": known or [], "allowedPaths": allowed or []}
        self.write("governance/idempotent-consumer-policy.json", json.dumps(p))

    def run_gate(self, report_only=False):
        args = [self.root]
        if report_only:
            args.append("--report")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = g.main(args)
        return rc, buf.getvalue()


class TestGateFIRESOnViolation(Base):
    """The gate MUST fail on planted violations — proof-of-fire tests."""

    def test_AIOKafkaConsumer_outside_runtime_fails(self):
        self.policy(mode="ratchet")
        self.write("app/raw_consumer.py", (
            "from aiokafka import AIOKafkaConsumer\n"
            "async def consume():\n"
            "    consumer = AIOKafkaConsumer('my-topic', bootstrap_servers='kafka:9092')\n"
            "    await consumer.start()\n"
        ))
        rc, out = self.run_gate()
        self.assertEqual(1, rc, f"gate must FAIL on AIOKafkaConsumer outside runtime.\n{out}")
        self.assertIn("::error", out)

    def test_KafkaConsumer_fails(self):
        self.policy(mode="ratchet")
        self.write("app/sync_consumer.py", (
            "from kafka import KafkaConsumer\n"
            "consumer = KafkaConsumer('my-topic', bootstrap_servers=['kafka:9092'])\n"
        ))
        rc, out = self.run_gate()
        self.assertEqual(1, rc, f"gate must FAIL on KafkaConsumer.\n{out}")

    def test_consumer_run_fails(self):
        self.policy(mode="ratchet")
        self.write("app/runner.py", (
            "async def start(consumer):\n"
            "    await consumer.run(handler)\n"
        ))
        rc, out = self.run_gate()
        self.assertEqual(1, rc, f"gate must FAIL on consumer.run.\n{out}")

    def test_no_consumer_calls_passes(self):
        self.policy(mode="ratchet")
        self.write("app/clean.py", (
            "def process(event):\n"
            "    return event['payload']\n"
        ))
        rc, _out = self.run_gate()
        self.assertEqual(0, rc)

    def test_allowed_runtime_path_is_exempt(self):
        """The shared consumer runtime is the ONLY place allowed to use the raw API."""
        self.policy(mode="ratchet", allowed=["app/events/consumer_runtime.py"])
        self.write("app/events/consumer_runtime.py", (
            "from aiokafka import AIOKafkaConsumer\n"
            "class ConsumerRuntime:\n"
            "    def __init__(self):\n"
            "        self._consumer = AIOKafkaConsumer('topic')\n"
        ))
        rc, _out = self.run_gate()
        self.assertEqual(0, rc)

    def test_non_allowed_still_fails_when_another_path_is_allowed(self):
        self.policy(mode="ratchet", allowed=["app/events/consumer_runtime.py"])
        self.write("app/inline_consumer.py", (
            "from aiokafka import AIOKafkaConsumer\n"
            "c = AIOKafkaConsumer('t')\n"
        ))
        rc, out = self.run_gate()
        self.assertEqual(1, rc)


class TestBaselinePending(Base):
    def test_violation_exits_zero_in_baseline_pending(self):
        self.policy(mode="baseline-pending")
        self.write("app/raw.py", (
            "from aiokafka import AIOKafkaConsumer\n"
            "c = AIOKafkaConsumer('t')\n"
        ))
        rc, out = self.run_gate()
        self.assertEqual(0, rc)
        self.assertIn("::warning", out)

    def test_no_policy_defaults_to_baseline_pending(self):
        self.write("app/raw.py", (
            "from aiokafka import AIOKafkaConsumer\n"
            "c = AIOKafkaConsumer('t')\n"
        ))
        rc, _out = self.run_gate()
        self.assertEqual(0, rc)


class TestRatchet(Base):
    def test_known_debt_does_not_fail(self):
        self.write("app/old_consumer.py", (
            "c = KafkaConsumer('t', bootstrap_servers=['k:9092'])\n"
        ))
        self.policy(mode="ratchet", known=["app/old_consumer.py:1"])
        rc, out = self.run_gate()
        self.assertEqual(0, rc)
        self.assertIn("known-debt", out)

    def test_stale_known_entry_fails(self):
        self.policy(mode="ratchet", known=["app/gone.py:2"])
        rc, out = self.run_gate()
        self.assertEqual(1, rc)
        self.assertIn("stale-baseline", out)

    def test_report_always_exits_zero(self):
        self.policy(mode="ratchet")
        self.write("app/raw.py", "c = AIOKafkaConsumer('t')\n")
        rc, _out = self.run_gate(report_only=True)
        self.assertEqual(0, rc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
