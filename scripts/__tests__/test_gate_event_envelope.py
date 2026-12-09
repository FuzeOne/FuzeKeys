from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GATE = os.path.join(REPO_ROOT, "scripts", "gate_event_envelope.py")


def run_gate(root, *flags):
    return subprocess.run(
        [sys.executable, GATE, root, *flags],
        capture_output=True, text=True, timeout=180,
    )


class SyntheticRepo:
    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        subprocess.run(["git", "init", "-q", self.root], check=True)

    def write(self, rel, content):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def commit(self):
        subprocess.run(["git", "-C", self.root, "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", self.root, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "fixture"],
            check=True,
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._tmp.cleanup()


RATCHET_POLICY = json.dumps({"mode": "ratchet", "knownUnhandled": [], "nonVacuityFloor": 0})

VALID_ENVELOPE = """\
class EventEnvelope:
    event_id: str
    event_type: str
    schema_version: int
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    occurred_at: str
    payload: dict
"""

MISSING_FIELD_ENVELOPE = """\
class EventEnvelope:
    event_id: str
    event_type: str
    schema_version: int
    aggregate_type: str
    occurred_at: str
    payload: dict
"""


class TestGateEventEnvelope(unittest.TestCase):
    def test_envelope_missing_v2_field_fails(self):
        with SyntheticRepo() as repo:
            repo.write("src/envelopes.py", MISSING_FIELD_ENVELOPE)
            repo.write("governance/event-envelope-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_valid_v2_envelope_passes(self):
        with SyntheticRepo() as repo:
            repo.write("src/envelopes.py", VALID_ENVELOPE)
            repo.write("governance/event-envelope-policy.json", RATCHET_POLICY)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
