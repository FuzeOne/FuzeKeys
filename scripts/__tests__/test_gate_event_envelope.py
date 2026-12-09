"""Tests for scripts/gate_event_envelope.py.

These deliberately assert that the gate FAILS on a violation, not only that
it passes on a clean tree. A gate is only worth its runtime if it is known to
fire.

Run: python -m unittest discover -s scripts/__tests__ -p 'test_gate_event_envelope.py'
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
        timeout=180,
    )


class SyntheticRepo:
    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        subprocess.run(["git", "init", "-q", self.root], check=True)

    def write(self, rel: str, content: str) -> None:
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def policy(self, **fields) -> None:
        gov = os.path.join(self.root, "governance")
        os.makedirs(gov, exist_ok=True)
        with open(os.path.join(gov, "event-envelope-policy.json"), "w") as f:
            json.dump(fields, f)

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


# Zod schema that is on v2 (has eventId + aggregateType)
_V2_SCHEMA = """\
import { z } from 'zod'

export const UserCreatedEvent = z.object({
  eventId: z.string(),
  eventType: z.literal('user.created'),
  aggregateType: z.literal('user'),
  aggregateId: z.string(),
  aggregateVersion: z.number(),
  occurredAt: z.string(),
  payload: z.object({ userId: z.string() }),
})
"""

# Zod schema that is NOT on v2 (missing eventId and aggregateType)
_V1_SCHEMA = """\
import { z } from 'zod'

export const LegacyEvent = z.object({
  type: z.literal('legacy.event'),
  timestamp: z.string(),
  data: z.object({ id: z.string() }),
})
"""


class TestEnvelopeGateFires(unittest.TestCase):
    """Gate must catch schemas missing v2 envelope fields."""

    def test_missing_eventId_and_aggregate_fails_in_ratchet(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet")
            repo.write("src/events/schemas.ts", _V1_SCHEMA)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("::error", result.stdout)
        self.assertIn("LegacyEvent", result.stdout)

    def test_missing_eventId_only_fails_in_ratchet(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet")
            repo.write("src/events/schemas.ts",
                       "export const FooEvent = {\n"
                       "  aggregateType: 'foo',\n"
                       "  aggregateId: 'x',\n"
                       "}\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("FooEvent", result.stdout)


class TestEnvelopeGatePasses(unittest.TestCase):
    """Gate must PASS on compliant schemas and absent registries."""

    def test_v2_schema_passes(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet")
            repo.write("src/events/schemas.ts", _V2_SCHEMA)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_no_event_ts_files_is_vacuous_pass(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet")
            repo.write("src/app.ts", "export const x = 1\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_baseline_pending_warns_but_does_not_fail(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="baseline-pending")
            repo.write("src/events/schemas.ts", _V1_SCHEMA)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("::warning", result.stdout)

    def test_known_unhandled_topic_warns_not_fails(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet", knownUnhandled=["LegacyEvent"])
            repo.write("src/events/schemas.ts", _V1_SCHEMA)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("::warning", result.stdout)

    def test_report_flag_always_exits_zero(self):
        with SyntheticRepo() as repo:
            repo.policy(mode="ratchet")
            repo.write("src/events/schemas.ts", _V1_SCHEMA)
            repo.commit()
            result = run_gate(repo.root, "--report")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class TestEnvelopeResolvedEntry(unittest.TestCase):
    """A knownUnhandled entry that is now compliant must FAIL."""

    def test_resolved_known_topic_fails(self):
        with SyntheticRepo() as repo:
            # Policy lists a topic that is now on v2 (no longer a violation)
            repo.policy(mode="ratchet", knownUnhandled=["UserCreatedEvent"])
            repo.write("src/events/schemas.ts", _V2_SCHEMA)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("::error", result.stdout)
        self.assertIn("UserCreatedEvent", result.stdout)


if __name__ == "__main__":
    unittest.main()
