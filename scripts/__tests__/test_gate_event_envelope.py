"""Tests for scripts/gate_event_envelope.py.

Asserts the gate FAILS on a violation (mismatched event types in ratchet mode),
not merely that it passes on a clean tree. A gate that is only shown to pass
clean trees has never been shown to work.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_event_envelope.py' -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GATE = os.path.join(REPO_ROOT, "scripts", "gate_event_envelope.py")


def run_gate(root: str, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, GATE, root, *flags],
        capture_output=True,
        text=True,
        timeout=120,
    )


class SyntheticRepo:
    """A throwaway git repo — the gate walks git ls-files."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        subprocess.run(["git", "init", "-q", self.root], check=True)

    def write(self, rel: str, content: str) -> None:
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def commit(self) -> None:
        subprocess.run(["git", "-C", self.root, "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", self.root, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "fixture"],
            check=True,
        )

    def __enter__(self) -> "SyntheticRepo":
        return self

    def __exit__(self, *exc) -> None:
        self._tmp.cleanup()


RATCHET_POLICY = json.dumps({
    "mode": "ratchet",
    "floor": 0,
    "knownUnhandled": [],
})

BASELINE_POLICY = json.dumps({
    "mode": "baseline-pending",
    "floor": 0,
    "knownUnhandled": [],
})

# A minimal valid schemas.py that covers envelope v2 fields and all event types
VALID_SCHEMAS = '''\
from enum import Enum

class EventType(str, Enum):
    USER_CREATED = "user.created"
    USER_DELETED = "user.deleted"
    ORG_CREATED = "org.created"
    ORG_MEMBER_ADDED = "org.member.added"
    ORG_MEMBER_REMOVED = "org.member.removed"

class EventEnvelope:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    occurred_at: object
    payload: dict
'''

VALID_CONTRACT = json.dumps({
    "service": "testservice",
    "consumes": [
        {"eventType": "user.created"},
        {"eventType": "user.deleted"},
        {"eventType": "org.created"},
        {"eventType": "org.member.added"},
        {"eventType": "org.member.removed"},
    ],
    "emits": [],
})


class TestCleanRepoNoContract(unittest.TestCase):
    """No data-contract.json → vacuous pass."""

    def test_no_contract_passes(self):
        with SyntheticRepo() as repo:
            repo.write("src/app.py", "x = 1\n")
            repo.write("governance/event-envelope-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_no_contract_report_passes(self):
        with SyntheticRepo() as repo:
            repo.write("src/app.py", "x = 1\n")
            repo.write("governance/event-envelope-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root, "--report")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class TestCleanRepoWithMatchingEventTypes(unittest.TestCase):
    """Contract event types match Python schema → gate passes."""

    def test_matching_event_types_pass_in_ratchet(self):
        with SyntheticRepo() as repo:
            repo.write("data-contract.json", VALID_CONTRACT)
            repo.write("backend/app/events/schemas.py", VALID_SCHEMAS)
            repo.write("governance/event-envelope-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_matching_event_types_pass_baseline_pending(self):
        with SyntheticRepo() as repo:
            repo.write("data-contract.json", VALID_CONTRACT)
            repo.write("backend/app/events/schemas.py", VALID_SCHEMAS)
            repo.write("governance/event-envelope-policy.json", BASELINE_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class TestMismatchedEventTypes(unittest.TestCase):
    """Contract lists an event type not in Python schema → gate FAILS in ratchet mode."""

    def test_missing_event_type_fails_in_ratchet(self):
        """CRITICAL: gate must FAIL when a consumed event type is absent from Python source."""
        contract_with_unknown = json.dumps({
            "service": "testservice",
            "consumes": [
                {"eventType": "user.created"},
                {"eventType": "payment.processed"},  # not in schemas.py
            ],
            "emits": [],
        })
        # schemas.py only has user.created, not payment.processed
        schemas_partial = '''\
from enum import Enum

class EventType(str, Enum):
    USER_CREATED = "user.created"

class EventEnvelope:
    event_id: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
'''
        with SyntheticRepo() as repo:
            repo.write("data-contract.json", contract_with_unknown)
            repo.write("backend/app/events/schemas.py", schemas_partial)
            repo.write("governance/event-envelope-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertNotEqual(result.returncode, 0,
                            "gate must FAIL when a consumed event type is missing from Python source")
        self.assertIn("payment.processed", result.stdout + result.stderr)

    def test_missing_event_type_passes_in_baseline_pending(self):
        """In baseline-pending mode, missing event types emit warnings but exit 0."""
        contract_with_unknown = json.dumps({
            "service": "testservice",
            "consumes": [
                {"eventType": "payment.processed"},  # not in schemas.py
            ],
            "emits": [],
        })
        schemas_empty = '''\
class EventEnvelope:
    event_id: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
'''
        with SyntheticRepo() as repo:
            repo.write("data-contract.json", contract_with_unknown)
            repo.write("backend/app/events/schemas.py", schemas_empty)
            repo.write("governance/event-envelope-policy.json", BASELINE_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0,
                         "baseline-pending must exit 0 even with findings")

    def test_missing_v2_fields_fails_in_ratchet(self):
        """Gate must FAIL when EventEnvelope class is missing v2 required fields."""
        contract = json.dumps({
            "service": "testservice",
            "consumes": [{"eventType": "user.created"}],
            "emits": [],
        })
        # Envelope class is missing the v2 aggregate fields
        schemas_bad_envelope = '''\
class EventEnvelope:
    event_id: str
    event_type: str
    occurred_at: object
    payload: dict

USER_CREATED = "user.created"
'''
        with SyntheticRepo() as repo:
            repo.write("data-contract.json", contract)
            repo.write("backend/app/events/schemas.py", schemas_bad_envelope)
            repo.write("governance/event-envelope-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertNotEqual(result.returncode, 0,
                            "gate must FAIL when envelope class is missing v2 fields")

    def test_report_always_exits_0(self):
        """--report always exits 0 even with violations."""
        contract_with_unknown = json.dumps({
            "service": "testservice",
            "consumes": [{"eventType": "payment.processed"}],
            "emits": [],
        })
        schemas_empty = "x = 1\n"
        with SyntheticRepo() as repo:
            repo.write("data-contract.json", contract_with_unknown)
            repo.write("backend/app/events/schemas.py", schemas_empty)
            repo.write("governance/event-envelope-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root, "--report")
        self.assertEqual(result.returncode, 0, "--report must always exit 0")


if __name__ == "__main__":
    unittest.main()
