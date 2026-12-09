"""Tests for scripts/gate_event_envelope.py.

Asserts the gate FAILS on a schema file missing envelope v2 fields (not just that
it passes on a clean tree). A gate proven only on a clean tree may always take
its early-exit path and never actually check anything.

Creates synthetic git repos so git ls-files works correctly.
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


def _run(root: str, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, GATE, root, *flags],
        capture_output=True,
        text=True,
        timeout=60,
    )


class GitRepo:
    """Minimal synthetic git repo for the gate (which uses git ls-files)."""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        subprocess.run(["git", "init", "-q", self.root], check=True)
        subprocess.run(
            ["git", "-C", self.root, "config", "user.email", "t@t"], check=True
        )
        subprocess.run(
            ["git", "-C", self.root, "config", "user.name", "t"], check=True
        )

    def write(self, rel: str, content: str) -> None:
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def policy(self, mode: str = "baseline-pending", known: list | None = None) -> None:
        gov = os.path.join(self.root, "governance")
        os.makedirs(gov, exist_ok=True)
        with open(os.path.join(gov, "event-envelope-policy.json"), "w") as f:
            json.dump({"mode": mode, "knownUnhandled": known or []}, f)

    def commit(self) -> None:
        subprocess.run(["git", "-C", self.root, "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", self.root, "commit", "-qm", "fixture"],
            check=True,
            capture_output=True,
        )

    def __enter__(self) -> "GitRepo":
        return self

    def __exit__(self, *exc) -> None:
        self._tmp.cleanup()


GOOD_SCHEMA = """\
from pydantic import BaseModel

class EventEnvelope(BaseModel):
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
"""

BAD_SCHEMA = """\
from pydantic import BaseModel

class EventEnvelope(BaseModel):
    event_id: str
    event_type: str
    # NOTE: intentionally omits the aggregate fields
"""


class TestGateEventEnvelopeClean(unittest.TestCase):
    def test_no_schema_files_passes(self):
        """A repo with no event schema files vacuously passes."""
        with GitRepo() as repo:
            repo.write("backend/app/main.py", "# nothing here\n")
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_complete_v2_schema_passes_in_ratchet(self):
        """A schema with all v2 fields passes even in ratchet mode."""
        with GitRepo() as repo:
            repo.write("backend/app/events/schemas.py", GOOD_SCHEMA)
            repo.policy(mode="ratchet")
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_report_always_exits_0(self):
        """--report always exits 0 even if there are findings."""
        with GitRepo() as repo:
            repo.write("backend/app/events/schemas.py", BAD_SCHEMA)
            repo.policy(mode="ratchet")
            repo.commit()
            result = _run(repo.root, "--report")
        self.assertEqual(result.returncode, 0)


class TestGateEventEnvelopeViolations(unittest.TestCase):
    def test_missing_v2_fields_fails_in_ratchet(self):
        """A schema missing envelope v2 fields must fail in ratchet mode."""
        with GitRepo() as repo:
            repo.write("backend/app/events/schemas.py", BAD_SCHEMA)
            repo.policy(mode="ratchet")
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(
            result.returncode,
            1,
            "gate must fail when envelope v2 fields are missing in ratchet mode\n"
            + result.stdout,
        )

    def test_missing_v2_fields_passes_in_baseline_pending(self):
        """A schema missing v2 fields does NOT fail in baseline-pending mode."""
        with GitRepo() as repo:
            repo.write("backend/app/events/schemas.py", BAD_SCHEMA)
            repo.policy(mode="baseline-pending")
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_known_violation_passes_in_ratchet(self):
        """A schema in knownUnhandled warns but does not fail in ratchet mode."""
        with GitRepo() as repo:
            repo.write("backend/app/events/schemas.py", BAD_SCHEMA)
            repo.policy(
                mode="ratchet",
                known=["backend/app/events/schemas.py"],
            )
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_stale_entry_fails_in_ratchet(self):
        """A knownUnhandled entry that is now compliant must fail (shrink-only list)."""
        with GitRepo() as repo:
            repo.write("backend/app/events/schemas.py", GOOD_SCHEMA)
            repo.policy(
                mode="ratchet",
                known=["backend/app/events/schemas.py"],  # was bad, now fixed
            )
            repo.commit()
            result = _run(repo.root)
        self.assertEqual(
            result.returncode,
            1,
            "gate must fail when knownUnhandled lists an entry that is now compliant",
        )


if __name__ == "__main__":
    unittest.main()
