"""Self-tests for gate_idempotent_consumer.py — gate must FAIL on a planted violation."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import event_gate_lib as lib

import importlib.util
_spec = importlib.util.spec_from_file_location(
    "gate_idempotent_consumer",
    Path(__file__).resolve().parents[1] / "gate_idempotent_consumer.py",
)
gate = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
_spec.loader.exec_module(gate)


def _write(tmp: str, path: str, content: str) -> None:
    full = os.path.join(tmp, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as f:
        f.write(content)


class IdempotentConsumerGateTests(unittest.TestCase):
    def test_clean_code_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "backend/app/handler.py", "def handle_event(msg):\n    pass\n")
            findings = gate.find_violations(tmp, {"runtimePaths": []})
            self.assertEqual(findings, [])

    def test_aiokafka_consumer_is_flagged(self):
        """Gate must FAIL on a direct AIOKafkaConsumer call."""
        with tempfile.TemporaryDirectory() as tmp:
            _write(
                tmp,
                "backend/app/raw_consumer.py",
                "from aiokafka import AIOKafkaConsumer\n\n"
                "async def consume():\n"
                "    c = AIOKafkaConsumer('topic', bootstrap_servers='kafka:9092')\n",
            )
            findings = gate.find_violations(tmp, {"runtimePaths": []})
            self.assertTrue(len(findings) > 0, "AIOKafkaConsumer must be flagged")

    def test_kafka_consumer_import_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(
                tmp,
                "backend/app/consumer.py",
                "from kafka import KafkaConsumer\n\nc = KafkaConsumer('my-topic')\n",
            )
            findings = gate.find_violations(tmp, {"runtimePaths": []})
            self.assertTrue(len(findings) > 0, "KafkaConsumer import must be flagged")

    def test_consumer_run_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(
                tmp,
                "backend/app/worker.py",
                "async def start():\n"
                "    await consumer.run()\n",
            )
            findings = gate.find_violations(tmp, {"runtimePaths": []})
            self.assertTrue(len(findings) > 0, "consumer.run() must be flagged")

    def test_runtime_path_is_exempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(
                tmp,
                "backend/app/messaging/runtime.py",
                "from aiokafka import AIOKafkaConsumer\n\nclass ConsumerRuntime:\n    pass\n",
            )
            policy = {"runtimePaths": ["backend/app/messaging/"]}
            findings = gate.find_violations(tmp, policy)
            self.assertEqual(findings, [], "Runtime path must be exempt")

    def test_commented_line_is_not_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(
                tmp,
                "backend/app/notes.py",
                "# from aiokafka import AIOKafkaConsumer\n# don't use directly\n",
            )
            findings = gate.find_violations(tmp, {"runtimePaths": []})
            self.assertEqual(findings, [], "Commented-out code must not be flagged")

    def test_ratchet_mode_fails_on_new_violation(self):
        findings = ["backend/app/raw_consumer.py:4"]
        policy = {"mode": "ratchet", "knownUnhandled": []}
        rc = lib.apply_ratchet(findings, policy, "gate-idempotent-consumer")
        self.assertEqual(rc, 1, "New violation in ratchet mode must exit 1")

    def test_baseline_pending_exits_0_on_violation(self):
        findings = ["backend/app/raw_consumer.py:4"]
        policy = {"mode": "baseline-pending", "knownUnhandled": []}
        rc = lib.apply_ratchet(findings, policy, "gate-idempotent-consumer")
        self.assertEqual(rc, 0, "baseline-pending must exit 0 for new violations")

    def test_stale_known_unhandled_fails(self):
        findings = []
        policy = {"mode": "ratchet", "knownUnhandled": ["backend/app/raw_consumer.py:4"]}
        rc = lib.apply_ratchet(findings, policy, "gate-idempotent-consumer")
        self.assertEqual(rc, 1, "Stale knownUnhandled entry must exit 1")
