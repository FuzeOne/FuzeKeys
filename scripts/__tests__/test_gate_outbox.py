"""Tests for gate_outbox.py.

Asserts the gate FAILS (exit 1) on direct-producer violations when no policy file
is present (absent policy = fail mode — the strictest posture).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(os.path.dirname(__file__))))
GATE = os.path.join(REPO, "scripts", "gate_outbox.py")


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


SAFE_CODE = """\
# This module writes to the event_outbox table — it does NOT call a producer directly.
from app.models.event_runtime import EventOutbox

def publish_via_outbox(session, event_type, payload):
    session.add(EventOutbox(event_type=event_type, payload=payload))
"""

DIRECT_AIOKAFKA_PRODUCER = """\
from aiokafka import AIOKafkaProducer

async def bad_publish(topic, msg):
    producer = AIOKafkaProducer(bootstrap_servers="localhost:9092")
    await producer.start()
    await producer.send(topic, msg)
    await producer.stop()
"""

DIRECT_PRODUCE_CALL = """\
def bad_method(producer):
    producer.produce("user.created", value=b"payload")
    producer.flush()
"""

DIRECT_SEND_CALL = """\
async def bad_send(producer):
    await producer.send("org.member.added", value=b"data")
"""


class CleanRepoPasses(unittest.TestCase):
    def test_empty_repo_passes(self):
        d = tempfile.mkdtemp()
        code, out = run(d)
        self.assertEqual(code, 0, out)

    def test_safe_outbox_code_passes(self):
        d = tempfile.mkdtemp()
        _write(d, "app/events/outbox.py", SAFE_CODE)
        code, out = run(d)
        self.assertEqual(code, 0, out)

    def test_report_flag_always_exits_zero(self):
        d = tempfile.mkdtemp()
        _write(d, "bad.py", DIRECT_AIOKAFKA_PRODUCER)
        code, out = run(d, "--report")
        self.assertEqual(code, 0, out)

    def test_relay_path_is_exempt(self):
        """A file declared as the relay is allowed to call a producer."""
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "governance"))
        policy = {
            "mode": "fail",
            "relayPaths": ["relay.py"],
            "knownUnhandled": [],
        }
        with open(os.path.join(d, "governance", "outbox-policy.json"), "w") as fh:
            json.dump(policy, fh)
        _write(d, "relay.py", DIRECT_AIOKAFKA_PRODUCER)
        code, out = run(d)
        self.assertEqual(code, 0, out)


class ViolationsCauseFailure(unittest.TestCase):
    """Gate must FAIL (exit 1) on each planted violation — absent policy = fail mode."""

    def test_aiokafka_producer_instantiation_fails(self):
        d = tempfile.mkdtemp()
        _write(d, "app/events/broken.py", DIRECT_AIOKAFKA_PRODUCER)
        code, out = run(d)
        self.assertEqual(code, 1, f"Expected failure on AIOKafkaProducer, got:\n{out}")
        self.assertIn("O1", out)

    def test_direct_produce_call_fails(self):
        d = tempfile.mkdtemp()
        _write(d, "app/events/broken.py", DIRECT_PRODUCE_CALL)
        code, out = run(d)
        self.assertEqual(code, 1, f"Expected failure on .produce() call, got:\n{out}")

    def test_direct_send_to_topic_fails(self):
        d = tempfile.mkdtemp()
        _write(d, "app/events/broken.py", DIRECT_SEND_CALL)
        code, out = run(d)
        self.assertEqual(code, 1, f"Expected failure on .send() to topic, got:\n{out}")


class BaselinePendingModeExitsZero(unittest.TestCase):
    def test_violations_with_baseline_pending_policy_exit_zero(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "governance"))
        with open(os.path.join(d, "governance", "outbox-policy.json"), "w") as fh:
            json.dump({"mode": "baseline-pending", "relayPaths": [], "knownUnhandled": []}, fh)
        _write(d, "app/events/broken.py", DIRECT_AIOKAFKA_PRODUCER)
        code, out = run(d)
        self.assertEqual(code, 0, f"baseline-pending should exit 0 even with findings:\n{out}")
        self.assertIn("warning", out.lower())


if __name__ == "__main__":
    unittest.main()
