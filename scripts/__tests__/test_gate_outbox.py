"""Self-tests for gate_outbox.

THE KEY INVARIANT: tests assert the gate FAILS on a planted direct-producer call.
A gate that only tests the clean path enforces nothing.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gate_outbox as gate


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="gate-outbox-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        os.makedirs(os.path.join(self.root, "governance"), exist_ok=True)

    def write_policy(self, policy=None):
        with open(os.path.join(self.root, "governance/outbox-policy.json"), "w") as f:
            json.dump(
                policy if policy is not None else {
                    "mode": "ratchet",
                    "approvedRelayPaths": [],
                    "knownUnhandled": [],
                },
                f,
            )

    def write_py(self, rel, content):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(content)

    def run_gate(self, *flags):
        return gate.main([self.root, *flags])


class TestGateFIRESOnViolations(Base):
    def test_AIOKafkaProducer_outside_relay_fails(self):
        self.write_policy()
        self.write_py(
            "app/service.py",
            "producer = AIOKafkaProducer(bootstrap_servers='kafka:9092')\n",
        )
        self.assertEqual(self.run_gate(), 1)

    def test_KafkaProducer_outside_relay_fails(self):
        self.write_policy()
        self.write_py(
            "app/publisher.py",
            "p = KafkaProducer(bootstrap_servers=['kafka:9092'])\n",
        )
        self.assertEqual(self.run_gate(), 1)

    def test_producer_in_multiple_files_reports_all(self):
        self.write_policy()
        self.write_py("app/svc_a.py", "a = AIOKafkaProducer()\n")
        self.write_py("app/svc_b.py", "b = KafkaProducer()\n")
        self.assertEqual(self.run_gate(), 1)


class TestGatePassesOnCleanRepo(Base):
    def test_no_producer_calls_passes(self):
        self.write_policy()
        self.write_py(
            "app/service.py",
            "db.add(OutboxEvent(type='user.created', payload=data))\ndb.commit()\n",
        )
        self.assertEqual(self.run_gate(), 0)

    def test_producer_in_approved_relay_passes(self):
        self.write_policy({
            "mode": "ratchet",
            "approvedRelayPaths": ["app/outbox_relay.py"],
            "knownUnhandled": [],
        })
        self.write_py("app/outbox_relay.py", "producer = AIOKafkaProducer()\n")
        self.assertEqual(self.run_gate(), 0)

    def test_report_flag_always_exits_0(self):
        self.write_policy()
        self.write_py(
            "app/broken.py",
            "producer = AIOKafkaProducer(bootstrap_servers='kafka:9092')\n",
        )
        self.assertEqual(self.run_gate("--report"), 0)

    def test_baseline_pending_always_exits_0(self):
        self.write_policy({
            "mode": "baseline-pending",
            "approvedRelayPaths": [],
            "knownUnhandled": [],
        })
        self.write_py("app/broken.py", "producer = AIOKafkaProducer()\n")
        self.assertEqual(self.run_gate(), 0)

    def test_empty_repo_passes(self):
        self.write_policy()
        self.assertEqual(self.run_gate(), 0)
