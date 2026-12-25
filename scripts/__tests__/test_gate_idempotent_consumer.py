"""Tests for scripts/gate_idempotent_consumer.py.

Verifies the gate FAILS on raw Kafka consumer patterns and PASSES on
clean code or exempt paths.
Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_idempotent_consumer.py' -v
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
SCRIPT_PATH = os.path.join(REPO_ROOT, "scripts", "gate_idempotent_consumer.py")


def _write_policy(
    root: str,
    mode: str,
    runtime_package_paths: list = None,
    known: list = None,
) -> None:
    gov_dir = os.path.join(root, "governance")
    os.makedirs(gov_dir, exist_ok=True)
    policy = {
        "mode": mode,
        "runtimePackagePaths": runtime_package_paths or [],
        "knownUnhandled": known or [],
    }
    with open(os.path.join(gov_dir, "idempotent-consumer-policy.json"), "w") as fh:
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


class TestIdempotentConsumerGateViolation(unittest.TestCase):
    """Gate MUST exit 1 on raw Kafka consumer patterns."""

    def test_aiokafka_consumer_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/consumer.py", """\
                from aiokafka import AIOKafkaConsumer
                async def consume():
                    consumer = AIOKafkaConsumer('my-topic', bootstrap_servers='localhost:9092')
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_kafka_consumer_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/consumer.py", """\
                from kafka import KafkaConsumer
                consumer = KafkaConsumer('my-topic', bootstrap_servers='localhost:9092')
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_consumer_run_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/consumer.py", """\
                async def start(consumer):
                    await consumer.run()
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_from_consumer_group_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/consumer.py", """\
                def setup():
                    return from_consumer_group('my-group', topics=['my-topic'])
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestIdempotentConsumerGateExemptPath(unittest.TestCase):
    """Files under runtimePackagePaths are exempt from the gate."""

    def test_exempt_path_passes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail", runtime_package_paths=["packages/consumer-runtime/"])
            _write_py(tmpdir, "packages/consumer-runtime/runtime.py", """\
                from aiokafka import AIOKafkaConsumer
                # This IS the shared runtime — exempt
                async def run_consumer(topics, group_id):
                    consumer = AIOKafkaConsumer(*topics, group_id=group_id)
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_non_exempt_path_still_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail", runtime_package_paths=["packages/consumer-runtime/"])
            # This file is NOT under the exempt path
            _write_py(tmpdir, "myapp/consumer.py", """\
                from aiokafka import AIOKafkaConsumer
                consumer = AIOKafkaConsumer('topic', bootstrap_servers='localhost:9092')
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestIdempotentConsumerGateCompliant(unittest.TestCase):
    """Gate must exit 0 on clean Python files."""

    def test_clean_file_passes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/event_consumer.py", """\
                from mypackage.consumer_runtime import ConsumerRuntime

                async def handle_events():
                    # Uses the shared runtime — no raw consumer
                    runtime = ConsumerRuntime(group_id='my-group')
                    await runtime.start(['my-topic'])
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestIdempotentConsumerGateBaselinePending(unittest.TestCase):
    """In baseline-pending mode, violations exit 0."""

    def test_violation_with_baseline_pending_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "baseline-pending")
            _write_py(tmpdir, "myapp/consumer.py", """\
                from aiokafka import AIOKafkaConsumer
                consumer = AIOKafkaConsumer('my-topic', bootstrap_servers='localhost:9092')
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestIdempotentConsumerGateReportMode(unittest.TestCase):
    """--report flag must always exit 0."""

    def test_report_on_violation_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/consumer.py", """\
                from aiokafka import AIOKafkaConsumer
                consumer = AIOKafkaConsumer('my-topic', bootstrap_servers='localhost:9092')
            """)
            result = run_gate(tmpdir, "--report")
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


if __name__ == "__main__":
    unittest.main()
