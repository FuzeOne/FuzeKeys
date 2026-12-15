#!/usr/bin/env python3
"""Self-tests for gate_outbox.py.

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
import gate_outbox as g  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="gate-ob-")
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
        self.write("governance/outbox-policy.json", json.dumps(p))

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

    def test_AIOKafkaProducer_outside_allowed_fails(self):
        self.policy(mode="ratchet")
        self.write("app/inline_publish.py", (
            "from aiokafka import AIOKafkaProducer\n"
            "async def publish(topic, msg):\n"
            "    producer = AIOKafkaProducer(bootstrap_servers='kafka:9092')\n"
            "    await producer.send(topic, msg)\n"
        ))
        rc, out = self.run_gate()
        self.assertEqual(1, rc, f"gate must FAIL on AIOKafkaProducer outside outbox.\n{out}")
        self.assertIn("::error", out)

    def test_KafkaProducer_fails(self):
        self.policy(mode="ratchet")
        self.write("app/sync_publish.py", (
            "from kafka import KafkaProducer\n"
            "prod = KafkaProducer(bootstrap_servers=['kafka:9092'])\n"
        ))
        rc, out = self.run_gate()
        self.assertEqual(1, rc, f"gate must FAIL on KafkaProducer.\n{out}")

    def test_producer_send_fails(self):
        self.policy(mode="ratchet")
        self.write("app/router.py", (
            "async def send_event(producer, topic, payload):\n"
            "    await producer.send(topic, payload)\n"
        ))
        rc, out = self.run_gate()
        self.assertEqual(1, rc, f"gate must FAIL on producer.send call.\n{out}")

    def test_no_producer_calls_passes(self):
        self.policy(mode="ratchet")
        self.write("app/clean.py", (
            "def process():\n"
            "    return 42\n"
        ))
        rc, _out = self.run_gate()
        self.assertEqual(0, rc)

    def test_allowed_path_is_exempt(self):
        """The outbox relay module itself is allowed to call the producer API."""
        self.policy(mode="ratchet", allowed=["app/outbox_relay.py"])
        self.write("app/outbox_relay.py", (
            "from aiokafka import AIOKafkaProducer\n"
            "async def relay(producer, topic, payload):\n"
            "    producer = AIOKafkaProducer(bootstrap_servers='kafka:9092')\n"
            "    await producer.send(topic, payload)\n"
        ))
        rc, _out = self.run_gate()
        self.assertEqual(0, rc)

    def test_non_allowed_still_fails_when_another_path_is_allowed(self):
        self.policy(mode="ratchet", allowed=["app/outbox_relay.py"])
        self.write("app/inline.py", (
            "from aiokafka import AIOKafkaProducer\n"
            "prod = AIOKafkaProducer(bootstrap_servers='k:9092')\n"
        ))
        rc, out = self.run_gate()
        self.assertEqual(1, rc)


class TestBaselinePending(Base):
    def test_violation_exits_zero_in_baseline_pending(self):
        self.policy(mode="baseline-pending")
        self.write("app/pub.py", (
            "prod = AIOKafkaProducer(bootstrap_servers='k:9092')\n"
        ))
        rc, out = self.run_gate()
        self.assertEqual(0, rc)
        self.assertIn("::warning", out)

    def test_no_policy_defaults_to_baseline_pending(self):
        self.write("app/pub.py", (
            "prod = AIOKafkaProducer(bootstrap_servers='k:9092')\n"
        ))
        rc, _out = self.run_gate()
        self.assertEqual(0, rc)


class TestRatchet(Base):
    def test_known_debt_does_not_fail(self):
        self.write("app/legacy.py", (
            "prod = KafkaProducer(bootstrap_servers=['k:9092'])\n"
        ))
        self.policy(mode="ratchet", known=["app/legacy.py:1"])
        rc, out = self.run_gate()
        self.assertEqual(0, rc)
        self.assertIn("known-debt", out)

    def test_stale_known_entry_fails(self):
        self.policy(mode="ratchet", known=["app/gone.py:3"])
        rc, out = self.run_gate()
        self.assertEqual(1, rc)
        self.assertIn("stale-baseline", out)

    def test_report_always_exits_zero(self):
        self.policy(mode="ratchet")
        self.write("app/pub.py", "prod = AIOKafkaProducer()\n")
        rc, _out = self.run_gate(report_only=True)
        self.assertEqual(0, rc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
