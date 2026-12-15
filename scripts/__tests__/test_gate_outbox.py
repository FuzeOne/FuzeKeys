"""Tests for gate_outbox.py.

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
import gate_outbox
import event_gate_lib


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="gate-ob-")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def w(self, rel, content):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(content)
        return p

    def contract(self, emits=None, consumes=None):
        self.w("data-contract.json", json.dumps({
            "emits": emits or [],
            "consumes": consumes or [],
        }))

    def policy(self, mode="ratchet", known=None, runtime_paths=None):
        p = {
            "mode": mode,
            "knownUnhandled": known or [],
            "runtimePaths": runtime_paths or [],
        }
        self.w("governance/outbox-policy.json", json.dumps(p))


# ── vacuous pass when no emits ────────────────────────────────────────────────


class TestNoEmits(Base):
    def test_no_emits_passes_even_with_direct_produce_call(self):
        """When emits[] is empty there are no domain topics to protect."""
        self.contract(emits=[])
        # Plant a direct producer call
        self.w("backend/app/publisher.py", "from aiokafka import AIOKafkaProducer\n"
               "producer = AIOKafkaProducer(bootstrap_servers='localhost')\n")
        # It still needs to be a git-tracked file; since we're in a tempdir (no git),
        # git_ls_py_files falls back to os.walk — the file IS found, but emits=[] → skip
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_outbox.check(self.repo, policy=policy)
        self.assertEqual(findings, [])


# ── O1: direct producer detection ────────────────────────────────────────────


class TestDirectProducerDetection(Base):
    def _base_contract(self):
        self.contract(emits=[{"eventType": "keys.secret.created"}])

    def test_aiokafka_producer_outside_allowed_path_is_a_finding(self):
        """AIOKafkaProducer( outside runtimePaths MUST be detected."""
        self._base_contract()
        self.w("backend/app/events/relay.py",
               "from aiokafka import AIOKafkaProducer\n"
               "producer = AIOKafkaProducer(bootstrap_servers='kafka:9092')\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_outbox.check(self.repo, policy=policy)
        self.assertTrue(len(findings) > 0, "expected O1 finding for AIOKafkaProducer")
        self.assertTrue(any("O1:" in k for k, _ in findings))

    def test_kafka_producer_outside_allowed_path_is_a_finding(self):
        self._base_contract()
        self.w("backend/app/notify.py",
               "from kafka import KafkaProducer\n"
               "p = KafkaProducer(bootstrap_servers='kafka:9092')\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_outbox.check(self.repo, policy=policy)
        self.assertTrue(len(findings) > 0)

    def test_producer_send_outside_allowed_path_is_a_finding(self):
        self._base_contract()
        self.w("backend/app/worker.py",
               "async def run(producer):\n"
               "    await producer.send('topic', b'data')\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_outbox.check(self.repo, policy=policy)
        self.assertTrue(len(findings) > 0)

    def test_producer_in_runtime_path_is_allowed(self):
        """The outbox relay itself is allowed to call a broker."""
        self._base_contract()
        self.w("backend/app/outbox_relay.py",
               "from aiokafka import AIOKafkaProducer\n"
               "producer = AIOKafkaProducer(bootstrap_servers='kafka:9092')\n")
        policy = {
            "mode": "ratchet",
            "knownUnhandled": [],
            "runtimePaths": ["backend/app/outbox_relay.py"],
        }
        findings = gate_outbox.check(self.repo, policy=policy)
        self.assertEqual(findings, [])

    def test_runtime_path_prefix_covers_directory(self):
        """A runtimePaths directory entry covers all files underneath it."""
        self._base_contract()
        self.w("backend/app/outbox/relay.py",
               "from aiokafka import AIOKafkaProducer\n"
               "producer = AIOKafkaProducer(bootstrap_servers='kafka:9092')\n")
        policy = {
            "mode": "ratchet",
            "knownUnhandled": [],
            "runtimePaths": ["backend/app/outbox"],
        }
        findings = gate_outbox.check(self.repo, policy=policy)
        self.assertEqual(findings, [])

    def test_no_produce_calls_passes(self):
        """A backend with domain events but no direct produce calls passes."""
        self._base_contract()
        self.w("backend/app/keys.py",
               "async def create_secret(session, data):\n"
               "    session.add(EventOutbox(payload=data))\n"
               "    session.flush()\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_outbox.check(self.repo, policy=policy)
        self.assertEqual(findings, [])


# ── policy enforcement ────────────────────────────────────────────────────────


class TestPolicyEnforcement(Base):
    def test_baseline_pending_exits_zero_on_violation(self):
        self.contract(emits=[{"eventType": "keys.secret.created"}])
        self.w("backend/app/notify.py",
               "from kafka import KafkaProducer\n"
               "p = KafkaProducer(bootstrap_servers='kafka:9092')\n")
        policy = {"mode": "baseline-pending", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_outbox.check(self.repo, policy=policy)
        self.assertGreater(len(findings), 0)
        rc = event_gate_lib.apply_policy(policy, findings, "outbox")
        self.assertEqual(rc, 0)

    def test_ratchet_new_violation_exits_one(self):
        self.contract(emits=[{"eventType": "keys.secret.created"}])
        self.w("backend/app/notify.py",
               "from kafka import KafkaProducer\n"
               "p = KafkaProducer(bootstrap_servers='kafka:9092')\n")
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
        findings = gate_outbox.check(self.repo, policy=policy)
        self.assertGreater(len(findings), 0)
        rc = event_gate_lib.apply_policy(policy, findings, "outbox")
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
