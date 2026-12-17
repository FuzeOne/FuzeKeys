"""Self-tests for gate_idempotent_consumer.py.

CRITICAL DESIGN NOTE: These tests run FIRST in CI.  They assert the gate
FAILS on a planted violation so a broken gate shows up as a broken gate.
Tests run against synthetic git repos with NO policy file (strict ratchet
mode) unless a specific scenario is being tested.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GATE = os.path.join(REPO_ROOT, "scripts", "gate_idempotent_consumer.py")


def run_gate(root, *flags):
    return subprocess.run(
        [sys.executable, GATE, *flags, root],
        capture_output=True,
        text=True,
        timeout=60,
    )


# ---------------------------------------------------------------------------
# Synthetic git repo helper
# ---------------------------------------------------------------------------

class SyntheticRepo:
    """A throwaway git repo — the gate walks ``git ls-files``, so it needs one."""

    def __init__(self):
        self._tmp = tempfile.mkdtemp(prefix="gate-consumer-")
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
        parent = os.path.dirname(path)
        if parent != self._tmp:
            os.makedirs(parent, exist_ok=True)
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

RAW_CONSUMER = """\
from aiokafka import AIOKafkaConsumer

async def consume():
    consumer = AIOKafkaConsumer(bootstrap_servers="kafka:9092")
    await consumer.start()
    async for msg in consumer:
        print(msg)
    await consumer.stop()
"""

CLEAN_CODE = """\
def process_event(event):
    # Uses the shared consumer runtime; no raw AIOKafkaConsumer here.
    return event
"""


class TestGateIdempotentConsumer(unittest.TestCase):
    # ------------------------------------------------------------------
    # Critical: gate MUST fire on a raw consumer call (no policy = strict)
    # ------------------------------------------------------------------

    def test_raw_consumer_fails(self):
        """Gate exits non-zero when a raw AIOKafkaConsumer is found."""
        with SyntheticRepo() as repo:
            repo.write("worker.py", RAW_CONSUMER)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(
            result.returncode,
            1,
            f"Expected exit 1 on raw consumer.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    # ------------------------------------------------------------------
    # runtimePaths must suppress the violation
    # ------------------------------------------------------------------

    def test_runtime_path_passes(self):
        """Gate exits 0 when the offending file is under a declared runtimePaths prefix."""
        with SyntheticRepo() as repo:
            repo.write("backend/app/events/consumer.py", RAW_CONSUMER)
            os.makedirs(os.path.join(repo.root, "governance"), exist_ok=True)
            with open(
                os.path.join(
                    repo.root, "governance", "idempotent-consumer-policy.json"
                ),
                "w",
            ) as fh:
                json.dump(
                    {
                        "mode": "ratchet",
                        "runtimePaths": ["backend/app/events/"],
                        "knownUnhandled": [],
                    },
                    fh,
                )
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(
            result.returncode,
            0,
            f"Expected exit 0 for runtime path.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    # ------------------------------------------------------------------
    # Clean repo must pass
    # ------------------------------------------------------------------

    def test_clean_repo_passes(self):
        """Gate exits 0 when no consumer calls exist."""
        with SyntheticRepo() as repo:
            repo.write("app.py", CLEAN_CODE)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(
            result.returncode,
            0,
            f"Expected exit 0 on clean repo.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    # ------------------------------------------------------------------
    # --report must always exit 0
    # ------------------------------------------------------------------

    def test_report_flag_always_exits_zero(self):
        """--report exits 0 even when violations exist."""
        with SyntheticRepo() as repo:
            repo.write("worker.py", RAW_CONSUMER)
            repo.commit()
            result = run_gate(repo.root, "--report")
        self.assertEqual(
            result.returncode,
            0,
            f"Expected exit 0 with --report.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    # ------------------------------------------------------------------
    # baseline-pending policy must suppress failures
    # ------------------------------------------------------------------

    def test_baseline_pending_exits_zero(self):
        """Gate exits 0 when policy is baseline-pending, even with violations."""
        with SyntheticRepo() as repo:
            repo.write("worker.py", RAW_CONSUMER)
            os.makedirs(os.path.join(repo.root, "governance"), exist_ok=True)
            with open(
                os.path.join(
                    repo.root, "governance", "idempotent-consumer-policy.json"
                ),
                "w",
            ) as fh:
                json.dump(
                    {
                        "mode": "baseline-pending",
                        "runtimePaths": [],
                        "knownUnhandled": [],
                    },
                    fh,
                )
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(
            result.returncode,
            0,
            f"Expected exit 0 in baseline-pending mode.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
