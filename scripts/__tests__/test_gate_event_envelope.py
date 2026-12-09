"""Tests for scripts/gate_event_envelope.py.

ASSERTS THE GATE FAILS ON A VIOLATION — a gate proven only on a clean tree
is not a gate. These tests plant a topic schema missing the v2 envelope fields
and verify the gate exits non-zero in ratchet mode.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_event_envelope.py'
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE = str(REPO_ROOT / "scripts" / "gate_event_envelope.py")


def run_gate(root: str, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, GATE, root, *flags],
        capture_output=True, text=True, timeout=120,
    )


def _policy(tmp: str, mode: str = "ratchet", known: list | None = None) -> None:
    gov = os.path.join(tmp, "governance")
    os.makedirs(gov, exist_ok=True)
    with open(os.path.join(gov, "event-envelope-policy.json"), "w") as f:
        json.dump({"mode": mode, "knownUnhandled": known or []}, f)


def _write_topic_schema(tmp: str, name: str = "FooEvent", fields: list | None = None) -> None:
    """Write a minimal TypeScript topic schema file."""
    fields = fields or ["id", "name"]
    field_defs = "\n".join(f"  {fld}: z.string()," for fld in fields)
    Path(os.path.join(tmp, f"{name}.ts")).write_text(
        f"import {{ z }} from 'zod';\n"
        f"export const {name} = z.object({{\n{field_defs}\n}});\n"
    )


class VacuousPassTests(unittest.TestCase):
    """Gate passes when no topic schemas exist."""

    def test_no_ts_files_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_report_flag_always_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write_topic_schema(tmp, fields=["id"])  # violation
            r = run_gate(tmp, "--report")
        self.assertEqual(r.returncode, 0, r.stderr)


class RatchetModeTests(unittest.TestCase):
    """Gate MUST fail on a new violation in ratchet mode."""

    def test_missing_eventId_fails_in_ratchet(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write_topic_schema(tmp, name="FooEvent", fields=["id", "aggregateType"])
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 1,
                         f"gate should fail on missing eventId (ratchet mode)\n{r.stdout}\n{r.stderr}")

    def test_missing_aggregate_field_fails_in_ratchet(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write_topic_schema(tmp, name="FooEvent", fields=["eventId", "name"])
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 1,
                         f"gate should fail on missing aggregate* field (ratchet mode)\n{r.stdout}")

    def test_compliant_schema_passes_in_ratchet(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet")
            _write_topic_schema(tmp, name="FooEvent", fields=["eventId", "aggregateType", "name"])
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 0, f"compliant schema should pass\n{r.stdout}\n{r.stderr}")


class BaselinePendingModeTests(unittest.TestCase):
    """Gate exits 0 even with violations in baseline-pending mode."""

    def test_violation_exits_zero_in_baseline_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="baseline-pending")
            _write_topic_schema(tmp, name="FooEvent", fields=["id"])
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 0,
                         f"baseline-pending should not fail\n{r.stdout}\n{r.stderr}")


class KnownUnhandledTests(unittest.TestCase):
    """knownUnhandled entries warn and do not block; resolved entries fail."""

    def test_known_violation_warns_but_does_not_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet", known=["FooEvent"])
            _write_topic_schema(tmp, name="FooEvent", fields=["id"])
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 0,
                         f"known violation should warn, not fail\n{r.stdout}\n{r.stderr}")

    def test_resolved_known_entry_fails(self):
        """An entry in knownUnhandled that no longer has a violation should fail (cleanup enforced)."""
        with tempfile.TemporaryDirectory() as tmp:
            _policy(tmp, mode="ratchet", known=["GhostTopic"])
            # No schema defined for GhostTopic — it's resolved
            r = run_gate(tmp)
        self.assertEqual(r.returncode, 1,
                         f"resolved knownUnhandled entry should fail\n{r.stdout}\n{r.stderr}")
