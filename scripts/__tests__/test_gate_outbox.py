"""Self-tests for gate_outbox.py.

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
GATE = os.path.join(REPO_ROOT, "scripts", "gate_outbox.py")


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
        self._tmp = tempfile.mkdtemp(prefix="gate-outbox-")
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

DIRECT_PRODUCER = """\
from aiokafka import AIOKafkaProducer

async def publish(topic, value):
    producer = AIOKafkaProducer(bootstrap_servers="kafka:9092")
    await producer.start()
    await producer.send(topic, value)
    await producer.stop()
"""

CLEAN_CODE = """\
def process_event(event):
    # No Kafka producer here — routed through outbox relay.
    return event
"""


class TestGateOutbox(unittest.TestCase):
    # ------------------------------------------------------------------
    # Critical: gate MUST fire on a direct producer call (no policy = strict)
    # ------------------------------------------------------------------

    def test_direct_producer_fails(self):
        """Gate exits non-zero when a direct AIOKafkaProducer is found."""
        with SyntheticRepo() as repo:
            repo.write("publisher.py", DIRECT_PRODUCER)
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(
            result.returncode,
            1,
            f"Expected exit 1 on direct producer.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    # ------------------------------------------------------------------
    # exemptPaths must suppress the violation
    # ------------------------------------------------------------------

    def test_exempt_path_passes(self):
        """Gate exits 0 when the offending file is under an exemptPaths prefix."""
        with SyntheticRepo() as repo:
            # Place the violation inside the declared exempt directory.
            repo.write("relay/outbox_relay.py", DIRECT_PRODUCER)
            os.makedirs(os.path.join(repo.root, "governance"), exist_ok=True)
            with open(
                os.path.join(repo.root, "governance", "outbox-policy.json"), "w"
            ) as fh:
                json.dump(
                    {"mode": "ratchet", "exemptPaths": ["relay/"], "knownUnhandled": []},
                    fh,
                )
            repo.commit()
            result = run_gate(repo.root)
        self.assertEqual(
            result.returncode,
            0,
            f"Expected exit 0 for exempt path.\nstdout: {result.stdout}\nstderr: {result.stderr}",
        )

    # ------------------------------------------------------------------
    # Clean repo must pass
    # ------------------------------------------------------------------

    def test_clean_repo_passes(self):
        """Gate exits 0 when no producer calls exist."""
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
            repo.write("publisher.py", DIRECT_PRODUCER)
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
            repo.write("publisher.py", DIRECT_PRODUCER)
            os.makedirs(os.path.join(repo.root, "governance"), exist_ok=True)
            with open(
                os.path.join(repo.root, "governance", "outbox-policy.json"), "w"
            ) as fh:
                json.dump(
                    {"mode": "baseline-pending", "exemptPaths": [], "knownUnhandled": []},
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
