"""Tests for gate_idempotent_consumer.py.

DESIGN: The majority of tests assert the gate FAILS on a planted violation.
A gate that only passes on a clean tree is not proven — it is a green rectangle.
"""
import json
import os
import sys
import shutil
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gate_idempotent_consumer
import event_gate_lib


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="gate-ic-")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def w(self, rel, content):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(content)
        return p

    def policy(self, mode="ratchet", known=None, runtime_paths=None):
        p = {
            "mode": mode,
            "knownUnhandled": known or [],
            "runtimePaths": runtime_paths or [],
        }
        self.w("governance/idempotent-consumer-policy.json", json.dumps(p))


# ── I1: raw consumer detection ────────────────────────────────────────────────


class TestRawConsumerDetection(Base):
    def test_aiokafka_consumer_outside_runtime_is_a_finding(self):
        """AIOKafkaConsumer( outside runtimePaths MUST be detected."""
        self.w("backend/app/events/worker.py",
               "from aiokafka import AIOKafkaConsumer\n"
               "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_idempotent_consumer.check(self.repo, policy=policy)
        self.assertTrue(len(findings) > 0, "expected I1 finding for AIOKafkaConsumer")
        self.assertTrue(any("I1:" in k for k, _ in findings))

    def test_kafka_consumer_outside_runtime_is_a_finding(self):
        self.w("backend/app/listener.py",
               "from kafka import KafkaConsumer\n"
               "c = KafkaConsumer('my-topic', bootstrap_servers='kafka:9092')\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_idempotent_consumer.check(self.repo, policy=policy)
        self.assertTrue(len(findings) > 0)

    def test_aiokafka_qualified_outside_runtime_is_a_finding(self):
        self.w("backend/app/worker.py",
               "import aiokafka\n"
               "consumer = aiokafka.AIOKafkaConsumer('topic')\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_idempotent_consumer.check(self.repo, policy=policy)
        self.assertTrue(len(findings) > 0)

    def test_consumer_run_outside_runtime_is_a_finding(self):
        self.w("backend/app/runner.py",
               "async def start(consumer):\n"
               "    await consumer.run()\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_idempotent_consumer.check(self.repo, policy=policy)
        self.assertTrue(len(findings) > 0)

    def test_consumer_in_runtime_path_is_allowed(self):
        """The shared consumer runtime itself is allowed to use raw consumer APIs."""
        self.w("backend/app/events/runtime/consumer.py",
               "from aiokafka import AIOKafkaConsumer\n"
               "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n")
        policy = {
            "mode": "ratchet",
            "knownUnhandled": [],
            "runtimePaths": ["backend/app/events/runtime"],
        }
        findings = gate_idempotent_consumer.check(self.repo, policy=policy)
        self.assertEqual(findings, [])

    def test_runtime_path_exact_file_is_allowed(self):
        self.w("backend/app/events/consumer.py",
               "from aiokafka import AIOKafkaConsumer\n"
               "consumer = AIOKafkaConsumer('topic')\n")
        policy = {
            "mode": "ratchet",
            "knownUnhandled": [],
            "runtimePaths": ["backend/app/events/consumer.py"],
        }
        findings = gate_idempotent_consumer.check(self.repo, policy=policy)
        self.assertEqual(findings, [])

    def test_no_raw_consumer_calls_passes(self):
        """A backend with no raw consumer patterns passes."""
        self.w("backend/app/events/handler.py",
               "from app.runtime import dispatch\n\n"
               "async def handle(session, raw):\n"
               "    return await dispatch(session, raw)\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_idempotent_consumer.check(self.repo, policy=policy)
        self.assertEqual(findings, [])

    def test_empty_repo_passes(self):
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_idempotent_consumer.check(self.repo, policy=policy)
        self.assertEqual(findings, [])


# ── policy enforcement ────────────────────────────────────────────────────────


class TestPolicyEnforcement(Base):
    def test_baseline_pending_exits_zero_on_violation(self):
        self.w("backend/app/worker.py",
               "from aiokafka import AIOKafkaConsumer\n"
               "consumer = AIOKafkaConsumer('topic')\n")
        policy = {"mode": "baseline-pending", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_idempotent_consumer.check(self.repo, policy=policy)
        self.assertGreater(len(findings), 0)
        rc = event_gate_lib.apply_policy(policy, findings, "idempotent-consumer")
        self.assertEqual(rc, 0)

    def test_ratchet_new_violation_exits_one(self):
        self.w("backend/app/worker.py",
               "from aiokafka import AIOKafkaConsumer\n"
               "consumer = AIOKafkaConsumer('topic')\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_idempotent_consumer.check(self.repo, policy=policy)
        self.assertGreater(len(findings), 0)
        rc = event_gate_lib.apply_policy(policy, findings, "idempotent-consumer")
        self.assertEqual(rc, 1)

    def test_ratchet_known_violation_exits_zero(self):
        self.w("backend/app/worker.py",
               "from aiokafka import AIOKafkaConsumer\n"
               "consumer = AIOKafkaConsumer('topic')\n")
        # First get the finding key
        policy_no_known = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_idempotent_consumer.check(self.repo, policy=policy_no_known)
        self.assertGreater(len(findings), 0)
        known_key = findings[0][0]

        policy = {"mode": "ratchet", "knownUnhandled": [known_key], "runtimePaths": []}
        rc = event_gate_lib.apply_policy(policy, findings, "idempotent-consumer")
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
