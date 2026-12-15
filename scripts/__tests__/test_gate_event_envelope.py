"""Self-tests for gate_event_envelope.py.

CRITICAL DESIGN NOTE: These tests run FIRST in CI.  They assert each gate
FAILS on a planted violation, so a broken gate reports as a broken gate rather
than as a clean repo.  Tests run against synthetic git repos with NO policy
file (strict ratchet mode) unless a specific baseline-pending scenario is
being tested.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GATE = os.path.join(REPO_ROOT, "scripts", "gate_event_envelope.py")


def run_gate(root, *flags):
    return subprocess.run(
        [sys.executable, GATE, *flags, root],
        capture_output=True,
        text=True,
        timeout=60,
    )


# ---------------------------------------------------------------------------
# Synthetic git repo helper (gates use git ls-files to enumerate source files)
# ---------------------------------------------------------------------------

class SyntheticRepo:
    """A throwaway git repo — the gate walks ``git ls-files``, so it needs one."""

    def __init__(self):
        self._tmp = tempfile.mkdtemp(prefix="gate-envelope-")
        subprocess.run(["git", "init", "-q", self._tmp], check=True)
        subprocess.run(
            ["git", "-C", self._tmp, "config", "user.email", "t@t"], check=True
        )
        subprocess.run(
            ["git", "-C", self._tmp, "config", "user.name", "t"], check=True
        )

    @property
    def root(self):
        return self._tmp

    def write(self, rel, content):
        path = os.path.join(self._tmp, rel)
        os.makedirs(os.path.dirname(path) if os.path.dirname(rel) else self._tmp, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)

    def commit(self):
        subprocess.run(["git", "-C", self._tmp, "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", self._tmp, "commit", "-qm", "fixture"],
            check=True,
        )

    def cleanup(self):
        shutil.rmtree(self._tmp, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.cleanup()


# ---------------------------------------------------------------------------
# Planted violation fixtures
# ---------------------------------------------------------------------------

V1_VIOLATION = """\
class UserCreatedEvent:
    event_type: str = "user.created"
    user_id: str
"""

V2_CLEAN = """\
class UserCreatedEvent:
    event_id: str
    event_type: str = "user.created"
    schema_version: int = 2
    aggregate_type: str = "user"
    aggregate_id: str
    aggregate_version: int
    occurred_at: str
"""


class TestGateEventEnvelope(unittest.TestCase):
    # ------------------------------------------------------------------
    # Critical: gate MUST fire on a v1 violation (no policy = strict mode)
    # ------------------------------------------------------------------

    def test_v1_schema_fails(self):
        """Gate exits non-zero when a v1 schema (missing event_id) is found."""
        with SyntheticRepo() as repo:
            repo.write("schemas.py", V1_VIOLATION)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(
            result.returncode,
            1,
            f"Expected exit 1 on v1 violation.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )
        combined = result.stdout + result.stderr
        self.assertIn(
            "event_id",
            combined,
            f"Expected 'event_id' in output.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    # ------------------------------------------------------------------
    # Gate must NOT fire on a compliant v2 schema
    # ------------------------------------------------------------------

    def test_v2_schema_passes(self):
        """Gate exits 0 when all event schemas have event_id."""
        with SyntheticRepo() as repo:
            repo.write("schemas.py", V2_CLEAN)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(
            result.returncode,
            0,
            f"Expected exit 0 on v2 schema.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    # ------------------------------------------------------------------
    # --report must always exit 0, even with violations present
    # ------------------------------------------------------------------

    def test_report_flag_always_exits_zero(self):
        """--report exits 0 even when violations exist."""
        with SyntheticRepo() as repo:
            repo.write("schemas.py", V1_VIOLATION)
            repo.commit()
            result = run_gate(repo.root, "--report")
        self.assertEqual(
            result.returncode,
            0,
            f"Expected exit 0 with --report.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    # ------------------------------------------------------------------
    # Empty repo (no event schemas) must pass
    # ------------------------------------------------------------------

    def test_empty_repo_passes(self):
        """Gate exits 0 when no event schemas exist."""
        with SyntheticRepo() as repo:
            repo.write("util.py", "def helper(): pass\n")
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(
            result.returncode,
            0,
            f"Expected exit 0 on empty repo.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    # ------------------------------------------------------------------
    # baseline-pending policy must suppress failures (exit 0)
    # ------------------------------------------------------------------

    def test_baseline_pending_exits_zero(self):
        """Gate exits 0 when policy is baseline-pending, even with violations."""
        with SyntheticRepo() as repo:
            repo.write("schemas.py", V1_VIOLATION)
            os.makedirs(os.path.join(repo.root, "governance"), exist_ok=True)
            with open(
                os.path.join(repo.root, "governance", "event-envelope-policy.json"),
                "w",
            ) as fh:
                json.dump({"mode": "baseline-pending", "knownUnhandled": []}, fh)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(
            result.returncode,
            0,
            f"Expected exit 0 in baseline-pending mode.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
