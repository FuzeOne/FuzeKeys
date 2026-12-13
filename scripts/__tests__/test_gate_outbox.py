#!/usr/bin/env python3
"""Self-tests for gate_outbox.

Every case below asserts the gate FAILS on a planted violation. A gate proven
only on a clean tree is not a gate — it is a green rectangle that cannot fire.

Key cases:
  - A direct KafkaProducer( call outside allowed paths FAILS in ratchet mode.
  - In baseline-pending mode the same violation exits 0.
  - A file under a declared runtimePath is allowed and does NOT fail.
  - A clean repo (no producer calls) exits 0 in ratchet mode.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gate_outbox as gate  # noqa: E402

RATCHET = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
BASELINE = {"mode": "baseline-pending", "knownUnhandled": [], "runtimePaths": []}

DIRECT_PRODUCER_CODE = '''\
from kafka import KafkaProducer

def publish_event(topic, payload):
    producer = KafkaProducer(bootstrap_servers="kafka:9092")
    producer.send(topic, payload)
'''

CLEAN_CODE = '''\
def handle_event(payload):
    # Write to outbox table, never call a producer directly.
    session.add(EventOutbox(payload=payload))
    session.flush()
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="gate-outbox-")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def write(self, rel, content):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        return p

    def write_policy(self, policy):
        self.write("governance/outbox-policy.json", json.dumps(policy))


class ScanDirectProducersTests(Base):
    def test_kafka_producer_call_is_finding(self):
        self.write("backend/app/publisher.py", DIRECT_PRODUCER_CODE)
        findings = gate.scan_direct_producers(self.repo, RATCHET)
        self.assertTrue(
            any("direct-producer-call" in f for f in findings),
            f"expected a finding for KafkaProducer, got: {findings}",
        )

    def test_aiokafka_producer_is_finding(self):
        code = '''\
from aiokafka import AIOKafkaProducer
async def publish(topic, msg):
    producer = AIOKafkaProducer(bootstrap_servers="kafka:9092")
'''
        self.write("backend/app/worker.py", code)
        findings = gate.scan_direct_producers(self.repo, RATCHET)
        self.assertTrue(any("direct-producer-call" in f for f in findings))

    def test_producer_send_is_finding(self):
        code = '''\
def emit(producer, topic, msg):
    producer.send(topic, msg)
'''
        self.write("backend/app/emitter.py", code)
        findings = gate.scan_direct_producers(self.repo, RATCHET)
        self.assertTrue(any("direct-producer-call" in f for f in findings))

    def test_clean_code_no_finding(self):
        self.write("backend/app/handler.py", CLEAN_CODE)
        findings = gate.scan_direct_producers(self.repo, RATCHET)
        self.assertEqual(findings, [])

    def test_comment_line_not_flagged(self):
        code = "# KafkaProducer is used elsewhere, not here\n"
        self.write("backend/app/notes.py", code)
        findings = gate.scan_direct_producers(self.repo, RATCHET)
        self.assertEqual(findings, [])

    def test_runtime_path_allows_producer(self):
        self.write("backend/relay/outbox_relay.py", DIRECT_PRODUCER_CODE)
        policy = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": ["backend/relay"]}
        findings = gate.scan_direct_producers(self.repo, policy)
        self.assertEqual(
            findings, [],
            "producer call in a declared runtimePath should not be a finding",
        )

    def test_runtime_path_exact_file_allowed(self):
        self.write("backend/relay/relay.py", DIRECT_PRODUCER_CODE)
        policy = {
            "mode": "ratchet",
            "knownUnhandled": [],
            "runtimePaths": ["backend/relay/relay.py"],
        }
        findings = gate.scan_direct_producers(self.repo, policy)
        self.assertEqual(findings, [])


class RunModeTests(Base):
    def test_violation_in_ratchet_mode_fails(self):
        self.write("backend/app/publisher.py", DIRECT_PRODUCER_CODE)
        self.write_policy(RATCHET)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 1, "expected exit 1 on violation in ratchet mode")

    def test_violation_in_baseline_pending_exits_zero(self):
        self.write("backend/app/publisher.py", DIRECT_PRODUCER_CODE)
        self.write_policy(BASELINE)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 0, "expected exit 0 in baseline-pending mode")

    def test_clean_tree_ratchet_passes(self):
        self.write("backend/app/handler.py", CLEAN_CODE)
        self.write_policy(RATCHET)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 0)

    def test_report_flag_always_exits_zero(self):
        self.write("backend/app/publisher.py", DIRECT_PRODUCER_CODE)
        self.write_policy(RATCHET)
        rc = gate.run(self.repo, report_mode=True)
        self.assertEqual(rc, 0, "expected exit 0 in --report mode")

    def test_known_violation_does_not_fail(self):
        self.write("backend/app/publisher.py", DIRECT_PRODUCER_CODE)
        findings = gate.scan_direct_producers(self.repo, RATCHET)
        self.assertTrue(findings)
        policy = {"mode": "ratchet", "knownUnhandled": findings, "runtimePaths": []}
        self.write_policy(policy)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 0, "expected exit 0 when violation is in knownUnhandled")


if __name__ == "__main__":
    unittest.main()
