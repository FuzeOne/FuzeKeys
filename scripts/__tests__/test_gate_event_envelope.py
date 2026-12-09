"""Self-tests for gate_event_envelope.py — gate must FAIL on a planted violation."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import event_gate_lib as lib

import importlib.util
_spec = importlib.util.spec_from_file_location(
    "gate_event_envelope",
    Path(__file__).resolve().parents[1] / "gate_event_envelope.py",
)
gate = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
_spec.loader.exec_module(gate)


def _write(tmp: str, path: str, content: str) -> None:
    full = os.path.join(tmp, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as f:
        f.write(content)


ENVELOPE_V2_TS = """\
export interface FooCreatedEvent {
  eventId: string;
  aggregateId: string;
  aggregateType: string;
  aggregateVersion: number;
  payload: FooPayload;
}
"""

NON_ENVELOPE_TS = """\
export interface FooCreatedEvent {
  id: string;
  fooName: string;
  createdAt: string;
}
"""

ENVELOPE_V2_JSON = {
    "type": "object",
    "properties": {
        "eventId": {"type": "string"},
        "aggregateId": {"type": "string"},
        "aggregateType": {"type": "string"},
        "aggregateVersion": {"type": "integer"},
    },
}

NON_ENVELOPE_JSON = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "name": {"type": "string"},
    },
}


class EventEnvelopeGateTests(unittest.TestCase):
    def test_no_registry_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "backend/app/service.py", "def do():\n    pass\n")
            findings = gate.find_violations(tmp, {})
            self.assertEqual(findings, [])

    def test_ts_envelope_v2_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "contracts/events/foo.events.ts", ENVELOPE_V2_TS)
            findings = gate.find_ts_violations(tmp, {})
            self.assertEqual(findings, [], "Envelope v2 TS schema must pass")

    def test_ts_non_envelope_fails(self):
        """Gate must FAIL on a TypeScript event interface missing envelope v2 fields."""
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "contracts/events/foo.events.ts", NON_ENVELOPE_TS)
            findings = gate.find_ts_violations(tmp, {})
            self.assertTrue(len(findings) > 0, "Missing envelope v2 fields must be flagged")
            self.assertTrue(
                any("FooCreatedEvent" in f for f in findings),
                f"Finding should name FooCreatedEvent, got: {findings}",
            )

    def test_json_schema_envelope_v2_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "contracts", "events", "foo.events.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                json.dump(ENVELOPE_V2_JSON, f)
            findings = gate.find_json_violations(tmp, {})
            self.assertEqual(findings, [], "Envelope v2 JSON schema must pass")

    def test_json_schema_missing_fields_fails(self):
        """Gate must FAIL on a JSON schema missing envelope v2 fields."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "contracts", "events", "foo.events.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                json.dump(NON_ENVELOPE_JSON, f)
            findings = gate.find_json_violations(tmp, {})
            self.assertTrue(len(findings) > 0, "Missing envelope v2 fields in JSON must be flagged")

    def test_ratchet_mode_fails_on_new_violation(self):
        findings = ["contracts/events/foo.ts:1:FooEvent missing eventId"]
        policy = {"mode": "ratchet", "knownUnhandled": []}
        rc = lib.apply_ratchet(findings, policy, "gate-event-envelope")
        self.assertEqual(rc, 1, "New violation in ratchet mode must exit 1")

    def test_baseline_pending_exits_0_on_violation(self):
        findings = ["contracts/events/foo.ts:1:FooEvent missing eventId"]
        policy = {"mode": "baseline-pending", "knownUnhandled": []}
        rc = lib.apply_ratchet(findings, policy, "gate-event-envelope")
        self.assertEqual(rc, 0, "baseline-pending must exit 0 for new violations")

    def test_stale_known_unhandled_fails(self):
        findings = []
        policy = {"mode": "ratchet", "knownUnhandled": ["contracts/events/foo.ts:1"]}
        rc = lib.apply_ratchet(findings, policy, "gate-event-envelope")
        self.assertEqual(rc, 1, "Stale knownUnhandled entry must exit 1")
