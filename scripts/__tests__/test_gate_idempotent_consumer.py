#!/usr/bin/env python3
"""Self-tests for gate_idempotent_consumer.py.

FIRE tests assert the gate DETECTS violations, not just that it passes on a clean tree.
Every fire test deliberately plants a violation fixture and asserts the gate finds it.
"""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

_GATE_PATH = Path(__file__).resolve().parents[1] / "gate_idempotent_consumer.py"
_SPEC = importlib.util.spec_from_file_location("gate_idempotent_consumer", _GATE_PATH)
_GATE = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(_GATE)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="idem-consumer-test-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _write(self, rel: str, content: str) -> str:
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(content)
        return p

    def _policy(self, allowed=None, known_failing=None):
        policy = {
            "mode": "fail",
            "owner": "@test",
            "allowedConsumerPaths": allowed or [],
            "ratchet": {"knownFailing": known_failing or {}},
        }
        self._write("governance/idempotent-consumer-policy.json", json.dumps(policy))

    def _load_policy(self):
        p = os.path.join(self.root, "governance/idempotent-consumer-policy.json")
        if not os.path.isfile(p):
            return {}
        with open(p) as fh:
            return json.load(fh)

    def run_scan(self):
        return _GATE.scan(self.root, self._load_policy())

    def run_main(self, *extra_args):
        return _GATE.main(["--root", self.root] + list(extra_args))


class TestFireAIOKafkaConsumer(Base):
    def test_aiokafkaconsumer_outside_allowed_fires(self):
        """FIRE: AIOKafkaConsumer( in a service file should be caught."""
        self._write("backend/worker/consumer.py", """\
from aiokafka import AIOKafkaConsumer

async def consume_events():
    consumer = AIOKafkaConsumer('my-topic', bootstrap_servers='localhost:9092')
    await consumer.start()
    async for msg in consumer:
        process(msg)
""")
        self._policy()
        findings = self.run_scan()
        self.assertTrue(
            len(findings) > 0,
            "Expected gate to fire on AIOKafkaConsumer(, got no findings"
        )
        relpath = findings[0][0]
        self.assertIn("consumer.py", relpath)

    def test_aiokafkaconsumer_exits_1(self):
        """FIRE: main() must exit 1 when AIOKafkaConsumer is found."""
        self._write("workers/event_handler.py", """\
consumer = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')
""")
        self._policy()
        result = self.run_main()
        self.assertEqual(result, 1)


class TestFireKafkaConsumer(Base):
    def test_kafkaconsumer_outside_allowed_fires(self):
        """FIRE: KafkaConsumer( in a service file should be caught."""
        self._write("service/listener.py", """\
from kafka import KafkaConsumer

consumer = KafkaConsumer('my-topic', bootstrap_servers=['localhost:9092'])
for message in consumer:
    handle(message)
""")
        self._policy()
        findings = self.run_scan()
        self.assertTrue(
            len(findings) > 0,
            "Expected gate to fire on KafkaConsumer(, got no findings"
        )

    def test_consumer_run_pattern_fires(self):
        """FIRE: consumer.run( should be detected."""
        self._write("workers/runner.py", """\
async def start():
    await consumer.run()
""")
        self._policy()
        findings = self.run_scan()
        self.assertTrue(
            len(findings) > 0,
            "Expected gate to fire on consumer.run(, got no findings"
        )

    def test_kafka_consumer_method_fires(self):
        """FIRE: kafka.consumer( should be detected."""
        self._write("service/kafka_client.py", """\
import kafka
c = kafka.consumer('topic', servers=['localhost'])
""")
        self._policy()
        findings = self.run_scan()
        self.assertTrue(
            len(findings) > 0,
            "Expected gate to fire on kafka.consumer(, got no findings"
        )

    def test_multiple_violations_all_reported(self):
        """FIRE: multiple files each contributing a violation."""
        self._write("workers/a.py", "c = AIOKafkaConsumer('t', bootstrap_servers='x')\n")
        self._write("workers/b.py", "c = KafkaConsumer('t', bootstrap_servers=['x'])\n")
        self._policy()
        findings = self.run_scan()
        self.assertGreaterEqual(len(findings), 2)


class TestPassAllowedPaths(Base):
    def test_consumer_in_allowed_path_does_not_fire(self):
        """PASS: a file in allowedConsumerPaths is exempt."""
        self._write("backend/runtime/consumer_runtime.py", """\
from aiokafka import AIOKafkaConsumer

class ManagedConsumer:
    def __init__(self):
        self._consumer = AIOKafkaConsumer(bootstrap_servers='kafka:9092')
""")
        self._policy(allowed=["backend/runtime/"])
        findings = self.run_scan()
        self.assertEqual(findings, [], f"Expected no findings, got: {findings}")

    def test_exact_file_allowed_does_not_fire(self):
        """PASS: exact file listed in allowedConsumerPaths."""
        self._write("runtime.py", "c = KafkaConsumer('t')")
        self._policy(allowed=["runtime.py"])
        findings = self.run_scan()
        self.assertEqual(findings, [], f"Expected no findings, got: {findings}")

    def test_main_exits_0_when_clean(self):
        """PASS: main exits 0 when no raw Kafka consumer patterns found."""
        self._write("backend/app/routes.py", """\
from fastapi import APIRouter
router = APIRouter()

@router.post('/events')
def receive_event(payload: dict):
    return {'received': True}
""")
        self._policy()
        result = self.run_main()
        self.assertEqual(result, 0)

    def test_report_mode_always_exits_0(self):
        """PASS: --report never exits 1."""
        self._write("service.py", "c = AIOKafkaConsumer('t', bootstrap_servers='x')")
        self._policy()
        result = self.run_main("--report")
        self.assertEqual(result, 0)


class TestPassNoConsumerCode(Base):
    def test_fastapi_service_with_sqlalchemy_passes(self):
        """PASS: typical FastAPI + SQLAlchemy service has no raw Kafka consumer."""
        self._write("backend/app/main.py", """\
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import create_async_engine

app = FastAPI()

@app.get('/identities')
async def list_identities():
    return []
""")
        self._write("backend/app/models.py", """\
from sqlalchemy import Column, String
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class Identity(Base):
    __tablename__ = 'identities'
    id = Column(String, primary_key=True)
""")
        self._policy()
        findings = self.run_scan()
        self.assertEqual(findings, [])

    def test_empty_repo_passes(self):
        """PASS: a repo with no Python files has no violations."""
        self._policy()
        result = self.run_main()
        self.assertEqual(result, 0)

    def test_no_policy_file_passes_on_clean_code(self):
        """PASS: missing policy file, no violations in code."""
        self._write("app.py", "print('hello')")
        # No policy file written
        result = self.run_main()
        self.assertEqual(result, 0)


class TestRatchet(Base):
    def test_ratcheted_violation_does_not_exit_1(self):
        """Ratcheted files are counted but not fatal."""
        self._write("legacy/old_consumer.py", "c = KafkaConsumer('t', bootstrap_servers='x')")
        self._policy(known_failing={"legacy/old_consumer.py": "pre-runtime legacy code"})
        result = self.run_main()
        self.assertEqual(result, 0)

    def test_non_ratcheted_violation_still_exits_1(self):
        """FIRE: a new violation outside the ratchet must still fail."""
        self._write("legacy/old_consumer.py", "c = KafkaConsumer('t', bootstrap_servers='x')")
        self._write("new_service.py", "c = AIOKafkaConsumer('t', bootstrap_servers='x')")
        self._policy(known_failing={"legacy/old_consumer.py": "pre-runtime legacy code"})
        result = self.run_main()
        self.assertEqual(result, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
