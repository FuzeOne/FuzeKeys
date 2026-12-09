"""Tests for gate_event_envelope.py.

These assert the gate FAILS on planted violations, not merely that it passes on a
clean tree.  Passing is not evidence.  Absent policy file → mode=fail (the test
harness deliberately omits governance/event-envelope-policy.json so the gate runs
in its strictest posture).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(os.path.dirname(__file__))))
GATE = os.path.join(REPO, "scripts", "gate_event_envelope.py")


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


CONTRACT_V2 = {
    "service": "test",
    "consumes": [
        {"eventType": "user.created", "producer": "fuzefront", "aggregateType": "user"}
    ],
    "consumerRuntime": {
        "envelope": "v2",
        "schemaVersion": 2,
        "entrypoint": "app/events/consumer.py#dispatch",
    },
}

SCHEMA_V2_GOOD = """\
from pydantic import BaseModel, Field
from datetime import datetime

class EventEnvelope(BaseModel):
    event_id: str
    event_type: str
    schema_version: int
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    occurred_at: datetime
"""

SCHEMA_V2_MISSING_FIELD = """\
from pydantic import BaseModel
from datetime import datetime

class EventEnvelope(BaseModel):
    event_id: str
    event_type: str
    schema_version: int
    # aggregate_type: str   <- deliberately missing
    aggregate_id: str
    aggregate_version: int
    occurred_at: datetime
"""


class CleanRepoPasses(unittest.TestCase):
    def test_no_contract_passes(self):
        """A repo without a data-contract.json has nothing to check."""
        d = tempfile.mkdtemp()
        code, out = run(d)
        self.assertEqual(code, 0, out)

    def test_empty_consumes_passes(self):
        d = tempfile.mkdtemp()
        contract = {"service": "test", "consumes": [], "consumerRuntime": {}}
        _write(d, "data-contract.json", json.dumps(contract))
        code, out = run(d)
        self.assertEqual(code, 0, out)

    def test_v2_schema_with_all_fields_passes(self):
        d = tempfile.mkdtemp()
        _write(d, "data-contract.json", json.dumps(CONTRACT_V2))
        _write(d, "app/events/schemas.py", SCHEMA_V2_GOOD)
        code, out = run(d)
        self.assertEqual(code, 0, out)

    def test_report_always_exits_zero(self):
        d = tempfile.mkdtemp()
        contract = {**CONTRACT_V2, "consumerRuntime": {"envelope": "v1", "schemaVersion": 1}}
        _write(d, "data-contract.json", json.dumps(contract))
        code, out = run(d, "--report")
        self.assertEqual(code, 0, out)


class ViolationsCauseFailure(unittest.TestCase):
    """Gate must FAIL (exit 1) on each planted violation — absent policy = fail mode."""

    def test_v1_envelope_fails(self):
        """E1: consumerRuntime.envelope != 'v2' must be a failure."""
        d = tempfile.mkdtemp()
        contract = dict(CONTRACT_V2)
        contract["consumerRuntime"] = {"envelope": "v1", "schemaVersion": 1}
        _write(d, "data-contract.json", json.dumps(contract))
        code, out = run(d)
        self.assertEqual(code, 1, f"Expected failure on v1 envelope, got:\n{out}")
        self.assertIn("E1", out)

    def test_missing_schema_version_fails(self):
        """E1: schemaVersion != 2 must be a failure."""
        d = tempfile.mkdtemp()
        contract = dict(CONTRACT_V2)
        contract["consumerRuntime"] = {"envelope": "v2", "schemaVersion": 1}
        _write(d, "data-contract.json", json.dumps(contract))
        code, out = run(d)
        self.assertEqual(code, 1, f"Expected failure on schemaVersion=1, got:\n{out}")

    def test_missing_envelope_field_fails(self):
        """E2: EventEnvelope missing aggregate_type must fail."""
        d = tempfile.mkdtemp()
        _write(d, "data-contract.json", json.dumps(CONTRACT_V2))
        _write(d, "app/events/schemas.py", SCHEMA_V2_MISSING_FIELD)
        code, out = run(d)
        self.assertEqual(code, 1, f"Expected failure on missing field, got:\n{out}")
        self.assertIn("E2", out)

    def test_enum_gap_fails(self):
        """E3: a topic in consumes[] not in EventType enum must fail."""
        d = tempfile.mkdtemp()
        contract = {
            "service": "test",
            "consumes": [
                {"eventType": "org.deleted", "producer": "fuzefront", "aggregateType": "org"}
            ],
            "consumerRuntime": {
                "envelope": "v2",
                "schemaVersion": 2,
                "entrypoint": "app/events/consumer.py#dispatch",
            },
        }
        schema_no_org_deleted = SCHEMA_V2_GOOD + """\

from enum import Enum

class EventType(str, Enum):
    USER_CREATED = "user.created"
    # org.deleted deliberately absent
"""
        _write(d, "data-contract.json", json.dumps(contract))
        _write(d, "app/events/schemas.py", schema_no_org_deleted)
        code, out = run(d)
        self.assertEqual(code, 1, f"Expected failure on enum gap, got:\n{out}")
        self.assertIn("E3", out)


class BaselinePendingModeExitsZero(unittest.TestCase):
    def test_violations_with_baseline_pending_policy_exit_zero(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "governance"))
        with open(os.path.join(d, "governance", "event-envelope-policy.json"), "w") as fh:
            json.dump({"mode": "baseline-pending", "knownUnhandled": []}, fh)
        # Plant a violation
        contract = dict(CONTRACT_V2)
        contract["consumerRuntime"] = {"envelope": "v1", "schemaVersion": 1}
        _write(d, "data-contract.json", json.dumps(contract))
        code, out = run(d)
        self.assertEqual(code, 0, f"baseline-pending should exit 0 even with findings:\n{out}")
        self.assertIn("warning", out.lower())


if __name__ == "__main__":
    unittest.main()
