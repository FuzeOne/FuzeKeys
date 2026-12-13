#!/usr/bin/env python3
"""Self-tests for gate_event_envelope.

Every case below asserts the gate FAILS on a planted violation. A gate proven
only on a clean tree is not a gate — it is a green rectangle that cannot fire.

The violation case matters:
  - An Envelope class missing aggregate_version must FAIL in ratchet mode.
  - A topic in data-contract.json not in the Python registry must FAIL.
  - In baseline-pending mode the same violations must EXIT 0.
  - A clean v2 Envelope must EXIT 0 in ratchet mode.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gate_event_envelope as gate  # noqa: E402
import event_gate_lib as lib  # noqa: E402

RATCHET = {"mode": "ratchet", "knownUnhandled": []}
BASELINE = {"mode": "baseline-pending", "knownUnhandled": []}

V2_ENVELOPE = '''\
from pydantic import BaseModel
class EventEnvelope(BaseModel):
    event_id: str
    event_type: str
    schema_version: int
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    occurred_at: str
'''

MISSING_FIELD_ENVELOPE = '''\
from pydantic import BaseModel
class EventEnvelope(BaseModel):
    event_id: str
    event_type: str
    schema_version: int
    aggregate_type: str
    aggregate_id: str
    # aggregate_version intentionally omitted
    occurred_at: str
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="gate-envelope-")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def write(self, rel, content):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        return p

    def write_policy(self, policy):
        self.write("governance/event-envelope-policy.json", json.dumps(policy))


class EnvelopeV2FieldTests(Base):
    def test_v2_envelope_produces_no_findings(self):
        self.write("backend/app/events/schemas.py", V2_ENVELOPE)
        findings = gate.scan_envelope_classes(self.repo)
        self.assertEqual(findings, [])

    def test_missing_aggregate_version_is_a_finding(self):
        self.write("backend/app/events/schemas.py", MISSING_FIELD_ENVELOPE)
        findings = gate.scan_envelope_classes(self.repo)
        self.assertTrue(
            any("aggregate_version" in f or "EventEnvelope" in f for f in findings),
            f"expected a finding for missing aggregate_version, got: {findings}",
        )

    def test_non_envelope_class_not_flagged(self):
        source = '''\
class MyModel:
    name: str
    value: int
'''
        self.write("backend/app/models.py", source)
        findings = gate.scan_envelope_classes(self.repo)
        self.assertEqual(findings, [])


class TopicParityTests(Base):
    def test_contract_topic_in_python_enum_no_finding(self):
        self.write("backend/app/events/schemas.py", '''\
from enum import Enum
class EventType(str, Enum):
    USER_CREATED = "user.created"
''')
        self.write("data-contract.json", json.dumps({
            "consumes": [{"eventType": "user.created"}],
            "emits": [],
        }))
        findings = gate.scan_topic_parity(self.repo)
        self.assertEqual(findings, [])

    def test_contract_topic_missing_from_python_is_finding(self):
        self.write("backend/app/events/schemas.py", '''\
# no enum here
x = 1
''')
        self.write("data-contract.json", json.dumps({
            "consumes": [{"eventType": "user.created"}],
            "emits": [],
        }))
        findings = gate.scan_topic_parity(self.repo)
        self.assertTrue(
            any("user.created" in f for f in findings),
            f"expected finding for user.created, got: {findings}",
        )

    def test_no_contract_no_parity_findings(self):
        # No data-contract.json -> parity check is skipped
        findings = gate.scan_topic_parity(self.repo)
        self.assertEqual(findings, [])


class RunModeTests(Base):
    def test_violation_in_ratchet_mode_fails(self):
        self.write("app/schemas.py", MISSING_FIELD_ENVELOPE)
        self.write_policy(RATCHET)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 1, "expected exit 1 on violation in ratchet mode")

    def test_violation_in_baseline_pending_exits_zero(self):
        self.write("app/schemas.py", MISSING_FIELD_ENVELOPE)
        self.write_policy(BASELINE)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 0, "expected exit 0 in baseline-pending mode")

    def test_clean_tree_in_ratchet_mode_passes(self):
        self.write("app/schemas.py", V2_ENVELOPE)
        self.write_policy(RATCHET)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 0, "expected exit 0 on clean tree")

    def test_report_flag_always_exits_zero_on_violation(self):
        self.write("app/schemas.py", MISSING_FIELD_ENVELOPE)
        self.write_policy(RATCHET)
        rc = gate.run(self.repo, report_mode=True)
        self.assertEqual(rc, 0, "expected exit 0 in --report mode")

    def test_known_violation_does_not_fail(self):
        self.write("app/schemas.py", MISSING_FIELD_ENVELOPE)
        findings = gate.scan_envelope_classes(self.repo)
        self.assertTrue(findings)
        policy = {"mode": "ratchet", "knownUnhandled": findings}
        self.write_policy(policy)
        rc = gate.run(self.repo)
        self.assertEqual(rc, 0, "expected exit 0 when violation is in knownUnhandled")


if __name__ == "__main__":
    unittest.main()
