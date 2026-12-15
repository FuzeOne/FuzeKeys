#!/usr/bin/env python3
"""Self-tests for gate_event_envelope.py.

Each test asserts the gate FAILS on a planted violation. A gate proven only on
a clean tree is the exact problem this gate family was built to prevent.
"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gate_event_envelope as g  # noqa: E402

GATE = "gate-event-envelope"


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="gate-ee-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        os.makedirs(os.path.join(self.root, "governance"), exist_ok=True)
        os.makedirs(os.path.join(self.root, "app"), exist_ok=True)

    def write(self, rel, content):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)

    def policy(self, mode="ratchet", known=None, allowed=None):
        p = {"mode": mode, "knownUnhandled": known or [], "allowedPaths": allowed or []}
        self.write("governance/event-envelope-policy.json", json.dumps(p))

    def run_gate(self, report_only=False):
        args = [self.root]
        if report_only:
            args.append("--report")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = g.main(args)
        return rc, buf.getvalue()


class TestGateFIRESOnViolation(Base):
    """The gate MUST fail on a planted violation — this is the proof-of-fire test."""

    def test_v1_event_type_without_v2_fields_fails(self):
        """Core case: a file sets event_type but has none of the v2 envelope fields."""
        self.policy(mode="ratchet")
        self.write("app/publisher.py", (
            'def publish(event_type, payload):\n'
            '    msg = {"event_type": event_type, "payload": payload}\n'
            '    return msg\n'
        ))
        rc, out = self.run_gate()
        self.assertEqual(1, rc, f"gate must FAIL on v1 envelope pattern; got exit 0.\n{out}")
        self.assertIn("::error", out)

    def test_class_attribute_v1_pattern_fails(self):
        self.policy(mode="ratchet")
        self.write("app/events.py", (
            'class LegacyEvent:\n'
            '    event_type = "legacy.created"\n'
            '    payload: dict\n'
        ))
        rc, out = self.run_gate()
        self.assertEqual(1, rc, f"gate must FAIL on class with event_type only.\n{out}")

    def test_no_violations_passes(self):
        self.policy(mode="ratchet")
        self.write("app/clean.py", (
            '# no event-related code here\n'
            'def helper():\n'
            '    return 42\n'
        ))
        rc, _out = self.run_gate()
        self.assertEqual(0, rc)

    def test_v2_compliant_file_passes(self):
        """A file that has event_type AND the v2 envelope fields must NOT be flagged."""
        self.policy(mode="ratchet")
        self.write("app/v2_events.py", (
            'class EventEnvelope:\n'
            '    event_id: str\n'
            '    event_type: str\n'
            '    aggregate_type: str\n'
            '    aggregate_id: str\n'
            '    aggregate_version: int\n'
        ))
        rc, out = self.run_gate()
        self.assertEqual(0, rc, f"v2-compliant file must not be flagged.\n{out}")


class TestBaselinePending(Base):
    def test_violation_exits_zero_in_baseline_pending(self):
        self.policy(mode="baseline-pending")
        self.write("app/publisher.py", (
            'msg = {"event_type": "foo.bar", "payload": {}}\n'
        ))
        rc, out = self.run_gate()
        self.assertEqual(0, rc)
        self.assertIn("::warning", out)

    def test_no_policy_file_defaults_to_baseline_pending(self):
        """Missing policy must not cause an enforcing failure."""
        self.write("app/publisher.py", (
            'msg = {"event_type": "foo.bar"}\n'
        ))
        rc, _out = self.run_gate()
        self.assertEqual(0, rc)


class TestRatchet(Base):
    def test_known_debt_warns_but_does_not_fail(self):
        self.write("app/old.py", (
            'old_msg = {"event_type": "old.event"}\n'
        ))
        # Discover the key first via baseline-pending scan
        self.policy(mode="baseline-pending")
        rc, out = self.run_gate()
        self.assertEqual(0, rc)
        # Now set it as known debt in ratchet mode
        self.policy(mode="ratchet", known=["app/old.py:1"])
        rc, out = self.run_gate()
        self.assertEqual(0, rc, f"known-debt entry must not fail.\n{out}")
        self.assertIn("known-debt", out)

    def test_stale_known_entry_fails(self):
        """An entry in knownUnhandled with no matching finding must fail."""
        self.policy(mode="ratchet", known=["app/nonexistent.py:5"])
        rc, out = self.run_gate()
        self.assertEqual(1, rc)
        self.assertIn("stale-baseline", out)

    def test_report_always_exits_zero(self):
        self.policy(mode="ratchet")
        self.write("app/pub.py", 'x = {"event_type": "x.y"}\n')
        rc, _out = self.run_gate(report_only=True)
        self.assertEqual(0, rc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
