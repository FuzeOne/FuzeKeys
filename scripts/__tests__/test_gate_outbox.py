#!/usr/bin/env python3
"""Self-tests for gate_outbox.py.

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

_GATE_PATH = Path(__file__).resolve().parents[1] / "gate_outbox.py"
_SPEC = importlib.util.spec_from_file_location("gate_outbox", _GATE_PATH)
_GATE = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(_GATE)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="outbox-test-")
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
            "allowedProducerPaths": allowed or [],
            "ratchet": {"knownFailing": known_failing or {}},
        }
        self._write("governance/outbox-policy.json", json.dumps(policy))

    def _load_policy(self):
        p = os.path.join(self.root, "governance/outbox-policy.json")
        if not os.path.isfile(p):
            return {}
        with open(p) as fh:
            return json.load(fh)

    def run_scan(self):
        return _GATE.scan(self.root, self._load_policy())

    def run_main(self, *extra_args):
        return _GATE.main(["--root", self.root] + list(extra_args))


class TestFireAIOKafkaProducer(Base):
    def test_aiokafkaproducer_outside_allowed_fires(self):
        """FIRE: AIOKafkaProducer( in a service file should be caught."""
        self._write("backend/app/messaging.py", """\
from aiokafka import AIOKafkaProducer

async def publish(topic, msg):
    producer = AIOKafkaProducer(bootstrap_servers='localhost:9092')
    await producer.start()
    await producer.send(topic, msg)
    await producer.stop()
""")
        self._policy()
        findings = self.run_scan()
        self.assertTrue(
            len(findings) > 0,
            "Expected gate to fire on AIOKafkaProducer(, got no findings"
        )
        relpath = findings[0][0]
        self.assertIn("messaging.py", relpath)

    def test_aiokafkaproducer_in_main_exits_1(self):
        """FIRE: main() must exit 1 when AIOKafkaProducer is found."""
        self._write("backend/producer.py", "producer = AIOKafkaProducer(bootstrap_servers='x')")
        self._policy()
        result = self.run_main()
        self.assertEqual(result, 1)


class TestFireKafkaProducer(Base):
    def test_kafkaproducer_outside_allowed_fires(self):
        """FIRE: KafkaProducer( in a service file should be caught."""
        self._write("service/events.py", """\
from kafka import KafkaProducer

producer = KafkaProducer(bootstrap_servers=['localhost:9092'])
producer.send('my-topic', b'hello')
""")
        self._policy()
        findings = self.run_scan()
        self.assertTrue(
            len(findings) > 0,
            "Expected gate to fire on KafkaProducer(, got no findings"
        )

    def test_confluent_kafka_producer_fires(self):
        """FIRE: confluent_kafka.Producer( should be caught."""
        self._write("workers/publish.py", """\
import confluent_kafka
p = confluent_kafka.Producer({'bootstrap.servers': 'localhost'})
p.produce('topic', value='msg')
""")
        self._policy()
        findings = self.run_scan()
        self.assertTrue(
            len(findings) > 0,
            "Expected gate to fire on confluent_kafka.Producer(, got no findings"
        )

    def test_multiple_violations_all_reported(self):
        """FIRE: multiple files each contributing a violation."""
        self._write("svc/a.py", "from kafka import KafkaProducer\np = KafkaProducer(x='y')\n")
        self._write("svc/b.py", "from aiokafka import AIOKafkaProducer\np = AIOKafkaProducer()\n")
        self._policy()
        findings = self.run_scan()
        self.assertGreaterEqual(len(findings), 2)


class TestPassAllowedPaths(Base):
    def test_producer_in_allowed_path_does_not_fire(self):
        """PASS: a file in allowedProducerPaths is exempt."""
        self._write("backend/relay/outbox_relay.py", """\
from aiokafka import AIOKafkaProducer

async def relay_outbox():
    producer = AIOKafkaProducer(bootstrap_servers='kafka:9092')
    await producer.start()
""")
        self._policy(allowed=["backend/relay/"])
        findings = self.run_scan()
        self.assertEqual(findings, [], f"Expected no findings, got: {findings}")

    def test_exact_file_allowed_path_does_not_fire(self):
        """PASS: exact file path listed in allowedProducerPaths."""
        self._write("outbox_producer.py", "p = KafkaProducer(bootstrap_servers='x')")
        self._policy(allowed=["outbox_producer.py"])
        findings = self.run_scan()
        self.assertEqual(findings, [], f"Expected no findings, got: {findings}")

    def test_main_exits_0_when_clean(self):
        """PASS: main exits 0 when no Kafka producer patterns found."""
        self._write("backend/app/routes.py", """\
from fastapi import APIRouter
router = APIRouter()

@router.get('/health')
def health():
    return {'status': 'ok'}
""")
        self._policy()
        result = self.run_main()
        self.assertEqual(result, 0)

    def test_report_mode_always_exits_0(self):
        """PASS: --report never exits 1."""
        self._write("service.py", "producer = AIOKafkaProducer(bootstrap_servers='x')")
        self._policy()
        result = self.run_main("--report")
        self.assertEqual(result, 0)


class TestPassNoProducerCode(Base):
    def test_fastapi_service_with_no_kafka_passes(self):
        """PASS: a typical FastAPI service has no Kafka producer patterns."""
        self._write("backend/app/main.py", """\
from fastapi import FastAPI
from sqlalchemy import create_engine

app = FastAPI()

@app.get('/identities')
def list_identities():
    return []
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
        self._write("legacy/old_producer.py", "p = KafkaProducer(bootstrap_servers='x')")
        self._policy(known_failing={"legacy/old_producer.py": "pre-outbox legacy code"})
        result = self.run_main()
        self.assertEqual(result, 0)

    def test_non_ratcheted_violation_still_exits_1(self):
        """FIRE: a new violation outside the ratchet must still fail."""
        self._write("legacy/old_producer.py", "p = KafkaProducer(bootstrap_servers='x')")
        self._write("new_service.py", "p = AIOKafkaProducer(bootstrap_servers='x')")
        self._policy(known_failing={"legacy/old_producer.py": "pre-outbox legacy code"})
        result = self.run_main()
        self.assertEqual(result, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
