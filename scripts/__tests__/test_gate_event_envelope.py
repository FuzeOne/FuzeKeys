"""Tests for scripts/gate_event_envelope.py.

CRITICAL: These tests assert the gate FAILS (exit code 1) when given a planted
violation in ratchet mode.  A gate that only tests the happy path is not tested
at all — it may be silently broken and report green on a dirty repo.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_event_envelope.py' -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GATE = os.path.join(_REPO_ROOT, "scripts", "gate_event_envelope.py")


def _run(root: str, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, GATE, root, *extra],
        capture_output=True,
        text=True,
        timeout=120,
    )


def _write(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def _policy(tmp: str, mode: str = "ratchet") -> None:
    gov = os.path.join(tmp, "governance")
    os.makedirs(gov, exist_ok=True)
    with open(os.path.join(gov, "event-envelope-policy.json"), "w") as fh:
        json.dump({"version": 1, "mode": mode, "knownUnhandled": []}, fh)


# ---------------------------------------------------------------------------
# CRITICAL: gate must FAIL on a planted violation
# ---------------------------------------------------------------------------

class TestGateFails(unittest.TestCase):

    def test_fails_on_envelope_missing_all_three_fields(self):
        """Gate must exit 1 when an Envelope class is missing event_id, aggregate_id,
        and aggregate_type (ratchet mode)."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "events", "schemas.py"),
                "from pydantic import BaseModel\n"
                "class EventEnvelope(BaseModel):\n"
                "    event_type: str\n"
                "    schema_version: int\n"
                "    # missing: event_id, aggregate_id, aggregate_type\n",
            )
            result = _run(tmp)
        self.assertEqual(
            result.returncode, 1,
            msg=(
                "gate_event_envelope.py must exit 1 on an Envelope class that is "
                "missing required v2 fields in ratchet mode.\n"
                f"stdout: {result.stdout}\nstderr: {result.stderr}"
            ),
        )

    def test_fails_on_envelope_missing_event_id_only(self):
        """Gate must exit 1 when only event_id is missing."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "events", "schemas.py"),
                "from pydantic import BaseModel\n"
                "class EventEnvelope(BaseModel):\n"
                "    aggregate_id: str\n"
                "    aggregate_type: str\n"
                "    # missing: event_id\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 1,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_fails_on_incomplete_camel_case_envelope(self):
        """Missing eventId (camelCase variant) must also be caught."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "events", "schemas.py"),
                "from pydantic import BaseModel\n"
                "class DomainEventEnvelope(BaseModel):\n"
                "    aggregateId: str\n"
                "    aggregateType: str\n"
                "    # missing: eventId\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 1,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")


# ---------------------------------------------------------------------------
# Gate must PASS on clean input
# ---------------------------------------------------------------------------

class TestGatePasses(unittest.TestCase):

    def test_passes_on_complete_snake_case_envelope(self):
        """All three required snake_case fields present → exit 0."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "events", "schemas.py"),
                "from pydantic import BaseModel\n"
                "class EventEnvelope(BaseModel):\n"
                "    event_id: str\n"
                "    aggregate_id: str\n"
                "    aggregate_type: str\n"
                "    event_type: str\n"
                "    schema_version: int\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_passes_on_complete_camel_case_envelope(self):
        """All three required camelCase fields present → exit 0."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "events", "schemas.py"),
                "from pydantic import BaseModel\n"
                "class EventEnvelope(BaseModel):\n"
                "    eventId: str\n"
                "    aggregateId: str\n"
                "    aggregateType: str\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_passes_vacuously_when_no_event_schema_files(self):
        """No event schema files → vacuous pass (exit 0)."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            # Write a random Python file that is not an event schema
            _write(
                os.path.join(tmp, "models", "user.py"),
                "class User:\n    id: str\n    name: str\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_passes_vacuously_when_no_envelope_classes(self):
        """Event schema file exists but has no Envelope-named classes → vacuous pass."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "events", "schemas.py"),
                "from pydantic import BaseModel\n"
                "class UserCreatedPayload(BaseModel):\n"
                "    user_id: str\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_passes_in_baseline_pending_even_with_violations(self):
        """In baseline-pending mode violations are warnings only → exit 0."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="baseline-pending")
            _write(
                os.path.join(tmp, "events", "schemas.py"),
                "from pydantic import BaseModel\n"
                "class EventEnvelope(BaseModel):\n"
                "    event_type: str\n"
                "    # missing all three required fields\n",
            )
            result = _run(tmp)
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_report_mode_exits_0_with_violations(self):
        """--report always exits 0."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write(
                os.path.join(tmp, "events", "schemas.py"),
                "from pydantic import BaseModel\n"
                "class EventEnvelope(BaseModel):\n"
                "    event_type: str\n",
            )
            result = _run(tmp, "--report")
        self.assertEqual(result.returncode, 0,
                         msg=f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def test_fuzekeys_repo_itself_passes(self):
        """Running against the actual FuzeKeys repo must exit 0 (no false-positives)."""
        result = _run(_REPO_ROOT)
        self.assertEqual(
            result.returncode, 0,
            msg=(
                "gate_event_envelope.py produced a false-positive on the FuzeKeys repo.\n"
                f"stdout: {result.stdout}\nstderr: {result.stderr}"
            ),
        )


if __name__ == "__main__":
    unittest.main()
