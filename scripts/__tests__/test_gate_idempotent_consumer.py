"""Tests for gate_idempotent_consumer.py.

Asserts the gate FAILS (exit 1) on raw-consumer violations when no policy file
is present (absent policy = fail mode — the strictest posture).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(os.path.dirname(__file__))))
GATE = os.path.join(REPO, "scripts", "gate_idempotent_consumer.py")


def _write(d, rel, content):
    p = os.path.join(d, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(content)
    return p


def run(root, *flags):
    r = subprocess.run(
        [sys.executable, GATE, root, *flags],
        capture_output=True, text=True,
    )
    return r.returncode, r.stdout + r.stderr


SAFE_CONSUMER_RUNTIME = """\
# This IS the shared consumer runtime — it is allowed to instantiate consumers.
from aiokafka import AIOKafkaConsumer

async def run_consumer(topics, group_id):
    consumer = AIOKafkaConsumer(*topics, group_id=group_id)
    await consumer.start()
    # ... dispatch logic
    await consumer.stop()
"""

RAW_AIOKAFKA_OUTSIDE_RUNTIME = """\
# A service module that bypasses the shared runtime.
from aiokafka import AIOKafkaConsumer

async def rogue_consumer():
    c = AIOKafkaConsumer("user.events", group_id="rogue")
    await c.start()
    async for msg in c:
        print(msg)
    await c.stop()
"""

RAW_KAFKA_CONSUMER = """\
from kafka import KafkaConsumer

def sync_consumer():
    c = KafkaConsumer("my.topic", bootstrap_servers="localhost:9092")
    for msg in c:
        print(msg)
"""

CONSUMER_RUN_PATTERN = """\
from some_lib import consumer

async def bad():
    consumer.run(["user.events"])
"""


class CleanRepoPasses(unittest.TestCase):
    def test_empty_repo_passes(self):
        d = tempfile.mkdtemp()
        code, out = run(d)
        self.assertEqual(code, 0, out)

    def test_no_consumer_code_passes(self):
        d = tempfile.mkdtemp()
        _write(d, "app/models.py", "class User:\n    pass\n")
        code, out = run(d)
        self.assertEqual(code, 0, out)

    def test_report_flag_always_exits_zero(self):
        d = tempfile.mkdtemp()
        _write(d, "bad.py", RAW_AIOKAFKA_OUTSIDE_RUNTIME)
        code, out = run(d, "--report")
        self.assertEqual(code, 0, out)

    def test_runtime_path_is_exempt(self):
        """The file listed as the runtime is allowed to instantiate consumers."""
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "governance"))
        policy = {
            "mode": "fail",
            "runtimePaths": ["app/events/consumer.py"],
            "knownUnhandled": [],
        }
        with open(
            os.path.join(d, "governance", "idempotent-consumer-policy.json"), "w"
        ) as fh:
            json.dump(policy, fh)
        _write(d, "app/events/consumer.py", SAFE_CONSUMER_RUNTIME)
        code, out = run(d)
        self.assertEqual(code, 0, out)


class ViolationsCauseFailure(unittest.TestCase):
    """Gate must FAIL (exit 1) on each planted violation — absent policy = fail mode."""

    def test_aiokafka_consumer_outside_runtime_fails(self):
        d = tempfile.mkdtemp()
        _write(d, "app/services/bad.py", RAW_AIOKAFKA_OUTSIDE_RUNTIME)
        code, out = run(d)
        self.assertEqual(code, 1, f"Expected failure on AIOKafkaConsumer, got:\n{out}")
        self.assertIn("C1", out)

    def test_kafka_consumer_fails(self):
        d = tempfile.mkdtemp()
        _write(d, "app/ingest/legacy.py", RAW_KAFKA_CONSUMER)
        code, out = run(d)
        self.assertEqual(code, 1, f"Expected failure on KafkaConsumer, got:\n{out}")

    def test_consumer_run_pattern_fails(self):
        d = tempfile.mkdtemp()
        _write(d, "app/background/runner.py", CONSUMER_RUN_PATTERN)
        code, out = run(d)
        self.assertEqual(code, 1, f"Expected failure on consumer.run(), got:\n{out}")


class BaselinePendingModeExitsZero(unittest.TestCase):
    def test_violations_with_baseline_pending_policy_exit_zero(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "governance"))
        with open(
            os.path.join(d, "governance", "idempotent-consumer-policy.json"), "w"
        ) as fh:
            json.dump(
                {"mode": "baseline-pending", "runtimePaths": [], "knownUnhandled": []},
                fh,
            )
        _write(d, "app/services/bad.py", RAW_AIOKAFKA_OUTSIDE_RUNTIME)
        code, out = run(d)
        self.assertEqual(code, 0, f"baseline-pending should exit 0 even with findings:\n{out}")
        self.assertIn("warning", out.lower())


if __name__ == "__main__":
    unittest.main()
