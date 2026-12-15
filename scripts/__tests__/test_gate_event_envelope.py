"""Tests for gate_event_envelope.py.

DESIGN: The majority of tests assert the gate FAILS on a planted violation.
A gate proven only on a clean tree is not proven — it is a green rectangle.

Each test builds a minimal synthetic repo in a temp directory and calls
gate_event_envelope.check() directly to get findings, then optionally calls
main() to verify the exit code.
"""
import json
import os
import sys
import shutil
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gate_event_envelope
import event_gate_lib


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="gate-ee-")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def w(self, rel, content):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(content)
        return p

    def contract(self, **kwargs):
        base = {
            "consumerRuntime": {
                "envelope": "v2",
                "schemaVersion": 2,
                "entrypoint": "backend/app/events/consumer.py#dispatch",
            },
            "consumes": [],
            "emits": [],
        }
        base.update(kwargs)
        self.w("data-contract.json", json.dumps(base))

    def schemas_py(self, fields=None, enum_values=None):
        """Write a minimal schemas.py with an EventEnvelope class."""
        if fields is None:
            fields = [
                "event_id", "event_type", "schema_version",
                "aggregate_type", "aggregate_id", "aggregate_version",
                "occurred_at", "payload",
            ]
        if enum_values is None:
            enum_values = []

        field_lines = "\n".join(f"    {f}: str" for f in fields)
        enum_body = "\n".join(
            f'    {v.upper().replace(".", "_")} = "{v}"' for v in enum_values
        ) or "    pass"

        source = f"""
from enum import Enum
from pydantic import BaseModel

class EventType(str, Enum):
{enum_body}

class EventEnvelope(BaseModel):
{field_lines or "    pass"}
"""
        self.w("backend/app/events/schemas.py", source)

    def policy(self, mode="baseline-pending", known=None, **extra):
        p = {"mode": mode, "knownUnhandled": known or []}
        p.update(extra)
        self.w("governance/event-envelope-policy.json", json.dumps(p))


# ── E1: envelope version ──────────────────────────────────────────────────────


class TestE1EnvelopeVersion(Base):
    def test_v1_envelope_is_a_finding(self):
        self.contract(consumerRuntime={
            "envelope": "v1", "schemaVersion": 1,
            "entrypoint": "backend/app/events/consumer.py#dispatch",
        })
        findings = gate_event_envelope.check(self.repo)
        keys = [k for k, _ in findings]
        self.assertIn("E1:envelope-version", keys)

    def test_v1_schema_version_is_a_finding(self):
        self.contract(consumerRuntime={
            "envelope": "v2", "schemaVersion": 1,
            "entrypoint": "backend/app/events/consumer.py#dispatch",
        })
        findings = gate_event_envelope.check(self.repo)
        keys = [k for k, _ in findings]
        self.assertIn("E1:schema-version", keys)

    def test_v2_envelope_passes(self):
        self.contract()  # defaults to v2 / schemaVersion 2
        findings = gate_event_envelope.check(self.repo)
        e1_keys = [k for k, _ in findings if k.startswith("E1:")]
        self.assertEqual(e1_keys, [])

    def test_no_consumer_runtime_no_e1_finding(self):
        """A repo that has never set up a consumer runtime has nothing to check."""
        self.w("data-contract.json", json.dumps({"consumes": [], "emits": []}))
        findings = gate_event_envelope.check(self.repo)
        e1_keys = [k for k, _ in findings if k.startswith("E1:")]
        self.assertEqual(e1_keys, [])


# ── E2: topic parity ──────────────────────────────────────────────────────────


class TestE2TopicParity(Base):
    def test_contract_topic_missing_from_enum_is_a_finding(self):
        self.contract(consumes=[{"eventType": "user.created"}])
        # schemas.py with an empty EventType enum
        self.schemas_py(enum_values=[])
        findings = gate_event_envelope.check(self.repo)
        keys = [k for k, _ in findings]
        self.assertIn("E2:contract-not-in-enum:user.created", keys)

    def test_enum_topic_missing_from_contract_is_a_finding(self):
        self.contract(consumes=[])  # empty consumes
        self.schemas_py(enum_values=["user.created"])
        findings = gate_event_envelope.check(self.repo)
        keys = [k for k, _ in findings]
        self.assertIn("E2:enum-not-in-contract:user.created", keys)

    def test_matching_topics_pass(self):
        self.contract(consumes=[
            {"eventType": "user.created"},
            {"eventType": "user.deleted"},
        ])
        self.schemas_py(enum_values=["user.created", "user.deleted"])
        findings = gate_event_envelope.check(self.repo)
        e2_keys = [k for k, _ in findings if k.startswith("E2:")]
        self.assertEqual(e2_keys, [])


# ── E3: envelope fields ───────────────────────────────────────────────────────


class TestE3EnvelopeFields(Base):
    def test_missing_aggregate_id_is_a_finding(self):
        self.contract()
        # Envelope without aggregate_id
        self.schemas_py(fields=[
            "event_id", "event_type", "schema_version",
            "aggregate_type", "aggregate_version", "occurred_at", "payload",
        ])
        findings = gate_event_envelope.check(self.repo)
        keys = [k for k, _ in findings]
        # E3:missing-field:aggregate_id:<path>
        self.assertTrue(any("E3:missing-field:aggregate_id" in k for k in keys),
                        f"expected aggregate_id finding, got {keys}")

    def test_missing_occurred_at_is_a_finding(self):
        self.contract()
        self.schemas_py(fields=[
            "event_id", "event_type", "schema_version",
            "aggregate_type", "aggregate_id", "aggregate_version", "payload",
        ])
        findings = gate_event_envelope.check(self.repo)
        keys = [k for k, _ in findings]
        self.assertTrue(any("E3:missing-field:occurred_at" in k for k in keys),
                        f"expected occurred_at finding, got {keys}")

    def test_all_v2_fields_present_passes(self):
        self.contract()
        self.schemas_py(fields=[
            "event_id", "event_type", "schema_version",
            "aggregate_type", "aggregate_id", "aggregate_version",
            "occurred_at", "payload",
        ])
        findings = gate_event_envelope.check(self.repo)
        e3_keys = [k for k, _ in findings if k.startswith("E3:")]
        self.assertEqual(e3_keys, [])

    def test_camelcase_aliases_accepted(self):
        """An envelope using camelCase field names should pass the v2 check."""
        self.contract()
        # Write schemas.py with camelCase fields (no alias_generator in this test)
        source = """
from pydantic import BaseModel

class EventEnvelope(BaseModel):
    eventId: str
    eventType: str
    schemaVersion: int
    aggregateType: str
    aggregateId: str
    aggregateVersion: int
    occurredAt: str
    payload: dict
"""
        self.w("backend/app/events/schemas.py", source)
        findings = gate_event_envelope.check(self.repo)
        e3_keys = [k for k, _ in findings if k.startswith("E3:")]
        self.assertEqual(e3_keys, [])


# ── policy enforcement ────────────────────────────────────────────────────────


class TestPolicyEnforcement(Base):
    def test_baseline_pending_exits_zero_on_violation(self):
        """baseline-pending must never block CI even when violations exist."""
        self.contract(consumerRuntime={
            "envelope": "v1", "schemaVersion": 1,
            "entrypoint": "backend/app/events/consumer.py#dispatch",
        })
        self.policy(mode="baseline-pending")
        policy = event_gate_lib.load_policy(self.repo, "event-envelope")
        findings = gate_event_envelope.check(self.repo)
        self.assertGreater(len(findings), 0, "expected at least one finding")
        rc = event_gate_lib.apply_policy(policy, findings, "event-envelope")
        self.assertEqual(rc, 0)

    def test_ratchet_new_violation_exits_one(self):
        self.contract(consumerRuntime={
            "envelope": "v1", "schemaVersion": 1,
            "entrypoint": "backend/app/events/consumer.py#dispatch",
        })
        self.policy(mode="ratchet", known=[])
        policy = event_gate_lib.load_policy(self.repo, "event-envelope")
        findings = gate_event_envelope.check(self.repo)
        self.assertGreater(len(findings), 0, "expected at least one finding")
        rc = event_gate_lib.apply_policy(policy, findings, "event-envelope")
        self.assertEqual(rc, 1)

    def test_no_data_contract_no_findings(self):
        """A repo without data-contract.json has nothing to check."""
        findings = gate_event_envelope.check(self.repo)
        self.assertEqual(findings, [])


if __name__ == "__main__":
    unittest.main()
