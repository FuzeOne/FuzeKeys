#!/usr/bin/env python3
"""Self-tests for gate_idempotent_consumer.

Every case below asserts the gate FAILS on a planted violation. A gate proven
only on a clean tree is not a gate — it is a green rectangle that cannot fire.

Key cases:
  - AIOKafkaConsumer( outside allowed paths FAILS in ratchet mode.
  - KafkaConsumer( outside allowed paths FAILS in ratchet mode.
  - In baseline-pending mode the same violations exit 0.
  - A file under a declared runtimePath is allowed and does NOT fail.
  - A clean repo (no raw consumer calls) exits 0 in ratchet mode.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gate_idempotent_consumer as gate  # noqa: E402

RATCHET = {"mode": "ratchet", "knownUnhandled": [], "runtimePaths": []}
BASELINE = {"mode": "baseline-pending", "knownUnhandled": [], "runtimePaths": []}

AIOKAFKA_CONSUMER_CODE = '''\
from aiokafka import AIOKafkaConsumer

async def consume():
    consumer = AIOKafkaConsumer("my-topic", bootstrap_servers="kafka:9092")
    await consumer.start()
    async for msg in consumer:
        process(msg)
'''

KAFKA_CONSUMER_CODE = '''\
from kafka import KafkaConsumer

def run():
    consumer = KafkaConsumer("my-topic", bootstrap_servers="kafka:9092")
    for msg in consumer:
        process(msg)
'''

CONSUMER_RUN_CODE = '''\
async def start(consumer):
    await consumer.run(handle_message)
'''

CLEAN_CODE = '''\
from app.events.consumer import dispatch

async def handle(session, raw_event):
    outcome = dispatch(session, raw_event)
    return outcome
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="gate-idempotent-")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def write(self, rel, content):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        return p

    def write_policy(self, policy):
        self.write("governance/idempotent-consumer-policy.json", json.dumps(policy))


class ScanRawConsumersTests(Base):
    def test_aiokafka_consumer_is_finding(self):
        self.write("backend/app/worker.py", AIOKAFKA_CONSUMER_CODE)
        findings = gate.scan_raw_consumers(self.repo, RATCHET)
        self.assertTrue(
            any("raw-kafka-consumer" in f for f in findings),
            f"expected a finding for AIOKafkaConsumer, got: {findings}",
        )

    def test_kafka_consumer_is_finding(self):
        self.write("backend/app/worker.py", KAFKA_CONSUMER_CODE)
        findings = gate.scan_raw_consumers(self.repo, RATCHET)
        self.assertTrue(
            any("raw-kafka-consumer" in f for f in findings),
            f"expected a finding for KafkaConsumer, got: {findings}",
        )

    def test_consumer_run_is_finding(self):
        self.write("backend/app/worker.py", CONSUMER_RUN_CODE)
        findings = gate.scan_raw_consumers(self.repo, RATCHET)
        self.assertTrue(
            any("raw-kafka-consumer" in f for f in findings),
            f"expected a finding for consumer.run, got: {findings}",
        )

    def test_clean_code_no_finding(self):
        self.write("backend/app/handler.py", CLEAN_CODE)
        findings = gate.scan_raw_consumers(self.repo, RATCHET)
        self.assertEqual(findings, [])

    def test_comment_line_not_flagged(self):
        code = "# AIOKafkaConsumer is in the runtime package, not here\n"
        self.write("backend/app/notes.py", code)
        findings = gate.scan_raw_consumers(self.repo, RATCHET)
        self.assertEqual(findings, [])

    def test_runtime_path_allows_raw_consumer(self):
        self.write("backend/runtime/consumer_runtime.py", AIOKAFKA_CONSUMER_CODE)
        policy = {
            "mode": "ratchet",
            "knownUnhandled": [],
            "runtimePaths": ["backend/runtime"],
        }
        findings = gate.scan_raw_consumers(self.repo, policy)
        self.assertEqual(
            findings, [],
            "raw consumer call in a declared runtimePath should not be a finding",
        )

    def test_outside_runtime_path_still_flagged(self):
        self.write("backend/runtime/consumer_runtime.py", AIOKAFKA_CONSUMER_CODE)
        self.write("backend/app/bad_worker.py", AIOKAFKA_CONSUMER_CODE)
        policy = {
            "mode": "ratchet",
            "knownUnhandled": [],
            "runtimePaths": ["backend/runtime"],
        }
        findings = gate.scan_raw_consumers(self.repo, policy)
        self.assertTrue(
            any("bad_worker" in f for f in findings),
            "file outside runtimePath must still be flagged",
        )
        self.assertFalse(
            any("consumer_runtime" in f for f in findings),
            "file inside runtimePath must not be flagged",
        )


class RunModeTests(Base):
    def test_violation_in_ratchet_mode_fails(self):
        self.write("backend/app/worker.py", AIOKAFKA_CONSUMER_CODE)
        self.write_policy(RATCHET)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 1, "expected exit 1 on violation in ratchet mode")

    def test_violation_in_baseline_pending_exits_zero(self):
        self.write("backend/app/worker.py", AIOKAFKA_CONSUMER_CODE)
        self.write_policy(BASELINE)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 0, "expected exit 0 in baseline-pending mode")

    def test_clean_tree_ratchet_passes(self):
        self.write("backend/app/handler.py", CLEAN_CODE)
        self.write_policy(RATCHET)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 0)

    def test_report_flag_always_exits_zero(self):
        self.write("backend/app/worker.py", AIOKAFKA_CONSUMER_CODE)
        self.write_policy(RATCHET)
        rc = gate.run(self.repo, report_mode=True)
        self.assertEqual(rc, 0, "expected exit 0 in --report mode")

    def test_known_violation_does_not_fail(self):
        self.write("backend/app/worker.py", AIOKAFKA_CONSUMER_CODE)
        findings = gate.scan_raw_consumers(self.repo, RATCHET)
        self.assertTrue(findings)
        policy = {"mode": "ratchet", "knownUnhandled": findings, "runtimePaths": []}
        self.write_policy(policy)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 0, "expected exit 0 when violation is in knownUnhandled")


if __name__ == "__main__":
    unittest.main()
