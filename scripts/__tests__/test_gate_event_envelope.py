"""Tests for scripts/gate_event_envelope.py.

Verifies the gate FAILS on planted violations and PASSES on compliant code.
Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_event_envelope.py' -v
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
SCRIPT_PATH = os.path.join(REPO_ROOT, "scripts", "gate_event_envelope.py")


def _write_policy(root: str, mode: str, known: list = None) -> None:
    gov_dir = os.path.join(root, "governance")
    os.makedirs(gov_dir, exist_ok=True)
    policy = {"mode": mode, "knownUnhandled": known or []}
    with open(os.path.join(gov_dir, "event-envelope-policy.json"), "w") as fh:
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


class TestEnvelopeGateViolation(unittest.TestCase):
    """Gate MUST exit 1 when an envelope-like class is missing required v2 fields."""

    def test_class_named_envelope_missing_event_id_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            # Has "Envelope" in name but missing event_id and aggregate_id
            _write_py(tmpdir, "myapp/event_envelope.py", """\
                class MyEventEnvelope:
                    event_type: str
                    schema_version: int
                    # Missing event_id and aggregate_id
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_class_with_trigger_field_missing_aggregate_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            # Has event_type (trigger field) but missing aggregate_id/aggregate_type
            _write_py(tmpdir, "myapp/envelope.py", """\
                class MyEnvelope:
                    event_type: str
                    event_id: str
                    # Missing aggregate_id / aggregate_type
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestEnvelopeGateCompliant(unittest.TestCase):
    """Gate must exit 0 when all envelope classes have required v2 fields."""

    def test_fully_compliant_envelope_passes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            # Has all required v2 fields
            _write_py(tmpdir, "myapp/event_envelope.py", """\
                class MyEventEnvelope:
                    event_id: str
                    event_type: str
                    schema_version: int
                    aggregate_type: str
                    aggregate_id: str
                    aggregate_version: int
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_non_envelope_class_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            # Regular class, not envelope-like — should be ignored
            _write_py(tmpdir, "myapp/models.py", """\
                class UserModel:
                    name: str
                    email: str
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")

    def test_camel_case_v2_fields_pass(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            # Using camelCase variants of the required fields
            _write_py(tmpdir, "myapp/event_envelope.py", """\
                class EventEnvelope:
                    eventId: str
                    eventType: str
                    schemaVersion: int
                    aggregateType: str
                    aggregateId: str
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestEnvelopeGateBaselinePending(unittest.TestCase):
    """In baseline-pending mode, violations must still exit 0."""

    def test_violation_with_baseline_pending_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "baseline-pending")
            # Has "Envelope" in name but missing required fields
            _write_py(tmpdir, "myapp/event_envelope.py", """\
                class MyEventEnvelope:
                    event_type: str
                    schema_version: int
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestEnvelopeGateReportMode(unittest.TestCase):
    """--report flag must always exit 0, even with violations."""

    def test_report_on_violation_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "fail")
            _write_py(tmpdir, "myapp/event_envelope.py", """\
                class MyEventEnvelope:
                    event_type: str
                    # Missing event_id and aggregate fields
            """)
            result = run_gate(tmpdir, "--report")
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


class TestEnvelopeGateRatchetMode(unittest.TestCase):
    """Ratchet mode: new violations fail, known violations warn, stale entries fail."""

    def test_new_violation_in_ratchet_fails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            _write_policy(tmpdir, "ratchet", known=[])
            _write_py(tmpdir, "myapp/event_envelope.py", """\
                class MyEventEnvelope:
                    event_type: str
                    # Missing required fields
            """)
            result = run_gate(tmpdir)
        self.assertEqual(result.returncode, 1, msg=f"stdout={result.stdout}\nstderr={result.stderr}")


if __name__ == "__main__":
    unittest.main()
