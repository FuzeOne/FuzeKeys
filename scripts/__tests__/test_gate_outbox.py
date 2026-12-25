"""Tests for scripts/gate_outbox.py.

Verifies the gate FAILS on direct Kafka producer calls and PASSES on
clean code or exempt paths.
Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_outbox.py' -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT_PATH = os.path.join(REPO_ROOT, "scripts", "gate_outbox.py")


def _write_policy(
    root: str,
    mode: str,
    outbox_module_paths: list = None,
    known: list = None,
) -> None:
    gov_dir = os.path.join(root, "governance")
    os.makedirs(gov_dir, exist_ok=True)
    policy = {
        "mode": mode,
        "outboxModulePaths": outbox_module_paths or [],
        "knownUnhandled": known or [],
    }
    with open(os.path.join(gov_dir, "outbox-policy.json"), "w") as fh:
        json.dump(policy, fh)


def _write_py(root: str, relpath: str, source: str) -> None:
    full = os.path.join(root, relpath)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as fh:
        fh.write(textwrap.dedent(source))


def run_gate(root: str, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, SCRIPT_PATH, root, *flags],
        capture_output=True,
        text=True,
        timeout=120,
    )


class TestOutboxGateViolation(unittest.TestCase):
    """Gate MUST exit 1 on direct Kafka producer calls."""

    def test_kafka_producer_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/publisher.py", """\
                from kafka import KafkaProducer
                producer = KafkaProducer(bootstrap_servers='localhost:9092')
                producer.send('my-topic', b'hello')
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_aiokafka_producer_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/publisher.py", """\
                from aiokafka import AIOKafkaProducer
                async def publish():
                    p = AIOKafkaProducer(bootstrap_servers='localhost:9092')
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_producer_send_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/publisher.py", """\
                def publish(producer, msg):
                    producer.send('topic', msg)
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_producer_produce_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/publisher.py", """\
                def publish(producer, msg):
                    producer.produce('topic', msg)
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestOutboxGateExemptPath(unittest.TestCase):
    """Files under outboxModulePaths are exempt from the gate."""

    def test_exempt_path_passes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail", outbox_module_paths=["backend/app/outbox/"])
            _write_py(tmpdir, "backend/app/outbox/relay.py", """\
                from kafka import KafkaProducer
                # This is the actual outbox relay — exempt
                producer = KafkaProducer(bootstrap_servers='localhost:9092')
                producer.send('topic', b'msg')
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_non_exempt_path_still_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail", outbox_module_paths=["backend/app/outbox/"])
            # This file is NOT under the exempt path
            _write_py(tmpdir, "backend/app/services/my_service.py", """\
                from kafka import KafkaProducer
                producer = KafkaProducer(bootstrap_servers='localhost:9092')
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestOutboxGateCompliant(unittest.TestCase):
    """Gate must exit 0 on clean Python files."""

    def test_clean_file_passes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/services.py", """\
                from myapp.outbox import publish_via_outbox

                def create_order(order_data):
                    # Uses the outbox, not a direct producer
                    publish_via_outbox('order.created', order_data)
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestOutboxGateBaselinePending(unittest.TestCase):
    """In baseline-pending mode, violations exit 0."""

    def test_violation_with_baseline_pending_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "baseline-pending")
            _write_py(tmpdir, "myapp/publisher.py", """\
                from kafka import KafkaProducer
                producer = KafkaProducer(bootstrap_servers='localhost:9092')
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestOutboxGateReportMode(unittest.TestCase):
    """--report flag must always exit 0."""

    def test_report_on_violation_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/publisher.py", """\
                from kafka import KafkaProducer
                producer = KafkaProducer(bootstrap_servers='localhost:9092')
            """)
            result = run_gate(tmpdir, "--report")
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


if __name__ == "__main__":
    unittest.main()
