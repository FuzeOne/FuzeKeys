"""Self-tests for gate_event_envelope.

THE KEY INVARIANT: each test that plants a violation ASSERTS exit-code 1.
A gate that only tests the clean path is broken — it cannot distinguish a
corrupt repo from a clean one. Every E-code failure is exercised below.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gate_event_envelope as gate

BASE_CONTRACT = {
    "service": "test",
    "consumes": [
        {
            "eventType": "user.created",
            "producer": "frontend",
            "aggregateType": "user",
            "schema": "app/events/schemas.py#UserCreatedPayload",
        }
    ],
    "emits": [],
}

CLEAN_SCHEMA = """\
from enum import Enum


class EventType(str, Enum):
    USER_CREATED = "user.created"


class EventEnvelope:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    occurred_at: str
    payload: dict
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="gate-envelope-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        os.makedirs(os.path.join(self.root, "governance"), exist_ok=True)
        os.makedirs(os.path.join(self.root, "app/events"), exist_ok=True)

    def write_contract(self, contract=None):
        with open(os.path.join(self.root, "data-contract.json"), "w") as f:
            json.dump(contract if contract is not None else BASE_CONTRACT, f)

    def write_schema(self, content=CLEAN_SCHEMA):
        with open(os.path.join(self.root, "app/events/schemas.py"), "w") as f:
            f.write(content)

    def write_policy(self, policy=None):
        with open(
            os.path.join(self.root, "governance/event-envelope-policy.json"), "w"
        ) as f:
            json.dump(
                policy if policy is not None else {"mode": "ratchet", "knownUnhandled": []},
                f,
            )

    def run_gate(self, *flags):
        return gate.main([self.root, *flags])


class TestGateFIRESOnViolations(Base):
    """These tests exist SPECIFICALLY to prove the gate can fail.

    If you change these to assert 0, you have broken the gate's
    non-vacuity guarantee.
    """

    def test_E1_missing_aggregate_version_fails(self):
        self.write_contract()
        self.write_policy()
        self.write_schema("""\
from enum import Enum


class EventType(str, Enum):
    USER_CREATED = "user.created"


class EventEnvelope:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    # aggregate_version intentionally omitted
    occurred_at: str
    payload: dict
""")
        self.assertEqual(self.run_gate(), 1)

    def test_E1_missing_occurred_at_fails(self):
        self.write_contract()
        self.write_policy()
        self.write_schema("""\
from enum import Enum


class EventType(str, Enum):
    USER_CREATED = "user.created"


class EventEnvelope:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    # occurred_at intentionally omitted
    payload: dict
""")
        self.assertEqual(self.run_gate(), 1)

    def test_E1_envelope_class_entirely_missing_fails(self):
        self.write_contract()
        self.write_policy()
        self.write_schema("""\
from enum import Enum


class EventType(str, Enum):
    USER_CREATED = "user.created"
""")
        self.assertEqual(self.run_gate(), 1)

    def test_E2_contract_event_missing_from_enum_fails(self):
        self.write_contract()
        self.write_policy()
        # EventType has no members — user.created declared in contract but absent from enum
        self.write_schema("""\
from enum import Enum


class EventType(str, Enum):
    pass


class EventEnvelope:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    occurred_at: str
    payload: dict
""")
        self.assertEqual(self.run_gate(), 1)

    def test_E3_orphan_enum_value_fails(self):
        self.write_contract()
        self.write_policy()
        # ghost.event in enum but not in data-contract.json
        self.write_schema("""\
from enum import Enum


class EventType(str, Enum):
    USER_CREATED = "user.created"
    GHOST_EVENT = "ghost.event"


class EventEnvelope:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    occurred_at: str
    payload: dict
""")
        self.assertEqual(self.run_gate(), 1)


class TestGatePassesOnCleanRepo(Base):
    def test_clean_schema_passes(self):
        self.write_contract()
        self.write_policy()
        self.write_schema()
        self.assertEqual(self.run_gate(), 0)

    def test_no_contract_passes(self):
        # No data-contract.json and no consumes → nothing to check
        self.write_policy()
        self.assertEqual(self.run_gate(), 0)

    def test_report_flag_always_exits_0_even_with_violations(self):
        self.write_contract()
        self.write_policy()
        self.write_schema("""\
class EventEnvelope:
    event_id: str
""")
        self.assertEqual(self.run_gate("--report"), 0)

    def test_baseline_pending_always_exits_0(self):
        self.write_contract()
        self.write_policy({"mode": "baseline-pending", "knownUnhandled": []})
        self.write_schema("""\
class EventEnvelope:
    event_id: str
""")
        self.assertEqual(self.run_gate(), 0)

    def test_multiple_consumed_events_all_in_enum_passes(self):
        contract = {
            "service": "test",
            "consumes": [
                {"eventType": "user.created", "schema": "app/events/schemas.py#A"},
                {"eventType": "user.deleted", "schema": "app/events/schemas.py#B"},
            ],
            "emits": [],
        }
        self.write_contract(contract)
        self.write_policy()
        self.write_schema("""\
from enum import Enum


class EventType(str, Enum):
    USER_CREATED = "user.created"
    USER_DELETED = "user.deleted"


class EventEnvelope:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    occurred_at: str
    payload: dict
""")
        self.assertEqual(self.run_gate(), 0)
