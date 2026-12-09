"""Self-tests for gate_idempotent_consumer.

THE KEY INVARIANT: tests assert the gate FAILS on a planted raw consumer call.
A gate that only tests the clean path enforces nothing.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gate_idempotent_consumer as gate


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="gate-consumer-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        os.makedirs(os.path.join(self.root, "governance"), exist_ok=True)

    def write_policy(self, policy=None):
        with open(
            os.path.join(self.root, "governance/idempotent-consumer-policy.json"), "w"
        ) as f:
            json.dump(
                policy if policy is not None else {
                    "mode": "ratchet",
                    "approvedRuntimePaths": [],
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
    def test_AIOKafkaConsumer_outside_runtime_fails(self):
        self.write_policy()
        self.write_py(
            "app/event_listener.py",
            "consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n",
        )
        self.assertEqual(self.run_gate(), 1)

    def test_KafkaConsumer_outside_runtime_fails(self):
        self.write_policy()
        self.write_py(
            "app/listener.py",
            "c = KafkaConsumer('my-topic', group_id='fuzekeys')\n",
        )
        self.assertEqual(self.run_gate(), 1)

    def test_multiple_raw_consumers_all_reported(self):
        self.write_policy()
        self.write_py("app/svc_a.py", "a = AIOKafkaConsumer('t1')\n")
        self.write_py("app/svc_b.py", "b = KafkaConsumer('t2')\n")
        self.assertEqual(self.run_gate(), 1)


class TestGatePassesOnCleanRepo(Base):
    def test_webhook_ingestion_passes(self):
        self.write_policy()
        self.write_py(
            "app/events/ingress.py",
            "from app.events.consumer import dispatch\nresult = dispatch(session, raw)\n",
        )
        self.assertEqual(self.run_gate(), 0)

    def test_consumer_in_approved_runtime_passes(self):
        self.write_policy({
            "mode": "ratchet",
            "approvedRuntimePaths": ["app/events/consumer_runtime.py"],
            "knownUnhandled": [],
        })
        self.write_py(
            "app/events/consumer_runtime.py",
            "consumer = AIOKafkaConsumer('topic')\n",
        )
        self.assertEqual(self.run_gate(), 0)

    def test_report_flag_always_exits_0(self):
        self.write_policy()
        self.write_py(
            "app/broken.py",
            "consumer = AIOKafkaConsumer('topic')\n",
        )
        self.assertEqual(self.run_gate("--report"), 0)

    def test_baseline_pending_always_exits_0(self):
        self.write_policy({
            "mode": "baseline-pending",
            "approvedRuntimePaths": [],
            "knownUnhandled": [],
        })
        self.write_py("app/broken.py", "consumer = AIOKafkaConsumer('topic')\n")
        self.assertEqual(self.run_gate(), 0)

    def test_empty_repo_passes(self):
        self.write_policy()
        self.assertEqual(self.run_gate(), 0)
