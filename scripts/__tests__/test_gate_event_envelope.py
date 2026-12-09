#!/usr/bin/env python3
"""Self-tests for gate_event_envelope.py.

FIRE tests assert the gate DETECTS violations, not just that it passes on a clean tree.
A gate proven only on a clean tree is unproven.
"""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

_GATE_PATH = Path(__file__).resolve().parents[1] / "gate_event_envelope.py"
_SPEC = importlib.util.spec_from_file_location("gate_event_envelope", _GATE_PATH)
_GATE = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(_GATE)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="ev-env-test-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _write(self, rel: str, content: str) -> str:
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(content)
        return p

    def _policy(self, registry_ts=None, registry_python=None):
        """Write a policy file with the given registry paths."""
        policy = {
            "mode": "fail",
            "owner": "@test",
            "registry": {"ts": registry_ts, "python": registry_python},
            "ratchet": {"knownFailing": {}},
        }
        self._write("governance/event-envelope-policy.json", json.dumps(policy))

    def run_check(self):
        """Run gate.check_registry against this temp root."""
        policy_path = os.path.join(self.root, "governance/event-envelope-policy.json")
        if not os.path.isfile(policy_path):
            return []
        with open(policy_path) as fh:
            policy = json.load(fh)
        return _GATE.check_registry(policy, self.root)

    def run_main(self, *extra_args):
        return _GATE.main(["--root", self.root] + list(extra_args))


class TestPassNoRegistry(Base):
    def test_both_null_means_no_registry_passes(self):
        """PASS: neither registry path declared — repo doesn't use events."""
        self._policy(registry_ts=None, registry_python=None)
        violations = self.run_check()
        self.assertEqual(violations, [])

    def test_no_policy_file_passes(self):
        """PASS: missing policy file treated as no registry."""
        result = self.run_main()
        self.assertEqual(result, 0)

    def test_main_exits_0_when_no_registry(self):
        self._policy(registry_ts=None, registry_python=None)
        result = self.run_main()
        self.assertEqual(result, 0)

    def test_report_mode_always_exits_0(self):
        """PASS: --report never exits 1."""
        self._policy(registry_ts=None, registry_python=None)
        result = self.run_main("--report")
        self.assertEqual(result, 0)


class TestFireMissingEnvelopeFields(Base):
    def test_registry_missing_eventId_fires(self):
        """FIRE: a topic registry without eventId should be flagged."""
        # Write a TypeScript registry that lacks eventId
        self._write("src/events/registry.ts", """\
export const topics = {
  "user.created": {
    aggregateId: "string",
    aggregateType: "User",
    // eventId is MISSING — this violates envelope v2
    payload: {}
  }
};
""")
        self._policy(registry_ts="src/events/registry.ts")
        violations = self.run_check()
        self.assertTrue(
            len(violations) > 0,
            "Expected a violation for missing eventId, got none"
        )
        self.assertTrue(
            any("eventId" in v for v in violations),
            f"Expected 'eventId' mentioned in violations: {violations}"
        )

    def test_registry_missing_aggregate_fields_fires(self):
        """FIRE: a topic registry with eventId but no aggregateId/aggregateType fires."""
        self._write("src/events/registry.ts", """\
export const topics = {
  "order.placed": {
    eventId: "string",
    // aggregateId and aggregateType BOTH missing
    payload: {}
  }
};
""")
        self._policy(registry_ts="src/events/registry.ts")
        violations = self.run_check()
        self.assertTrue(
            len(violations) > 0,
            "Expected a violation for missing aggregate fields, got none"
        )
        self.assertTrue(
            any("aggregateId" in v or "aggregate" in v.lower() for v in violations),
            f"Expected aggregate field mention in violations: {violations}"
        )

    def test_nonexistent_registry_path_fires(self):
        """FIRE: declared registry path that does not exist."""
        self._policy(registry_ts="src/does-not-exist/registry.ts")
        violations = self.run_check()
        self.assertTrue(len(violations) > 0)
        self.assertTrue(any("does not exist" in v for v in violations))

    def test_main_exits_1_on_violation(self):
        """FIRE: enforcing mode exits 1 when there is a violation."""
        self._policy(registry_ts="src/ghost-registry.ts")
        result = self.run_main()
        self.assertEqual(result, 1)


class TestFireRegistryMismatch(Base):
    def test_ts_and_python_topic_mismatch_fires(self):
        """FIRE: TS and Python registries with different topic sets."""
        # TS registry has "user.created"
        self._write("src/registry.ts", """\
export const topics = {
  "user.created": { eventId: "string", aggregateId: "string", aggregateType: "User" }
};
""")
        # Python registry has "order.placed" — different topic
        self._write("src/registry.py", """\
TOPICS = {
  "order.placed": {"eventId": "string", "aggregateId": "string", "aggregateType": "Order"}
}
""")
        self._policy(
            registry_ts="src/registry.ts",
            registry_python="src/registry.py",
        )
        violations = self.run_check()
        self.assertTrue(
            len(violations) > 0,
            "Expected a mismatch violation between TS and Python registries"
        )

    def test_report_mode_exits_0_on_violation(self):
        """--report always exits 0 even when violations exist."""
        self._policy(registry_ts="nonexistent.ts")
        result = self.run_main("--report")
        self.assertEqual(result, 0)


class TestPassWithProperRegistry(Base):
    def test_proper_envelope_v2_registry_passes(self):
        """PASS: a registry with all required envelope v2 fields."""
        self._write("src/events/registry.ts", """\
export const topics = {
  "payment.processed": {
    eventId: "string",
    aggregateId: "string",
    aggregateType: "Payment",
    payload: { amount: "number" }
  }
};
""")
        self._policy(registry_ts="src/events/registry.ts")
        violations = self.run_check()
        self.assertEqual(violations, [], f"Expected no violations, got: {violations}")

    def test_python_registry_with_all_fields_passes(self):
        """PASS: Python-only registry with all required fields."""
        self._write("events/registry.py", """\
TOPICS = {
    "account.created": {
        "eventId": "str",
        "aggregateId": "str",
        "aggregateType": "Account",
    }
}
""")
        self._policy(registry_python="events/registry.py")
        violations = self.run_check()
        self.assertEqual(violations, [], f"Expected no violations, got: {violations}")

    def test_matching_ts_and_python_registries_no_cross_fire(self):
        """PASS: when only one registry is declared (Python-only), no parity check runs."""
        # Parity check only runs when BOTH ts and python are non-null.
        # Python-only registry with correct envelope fields must pass cleanly.
        self._write("src/registry.py", """\
TOPICS = {
    "user.updated": {"eventId": "str", "aggregateId": "str", "aggregateType": "User"}
}
""")
        self._policy(
            registry_ts=None,
            registry_python="src/registry.py",
        )
        violations = self.run_check()
        # With only Python declared, parity check is skipped — no mismatch violation
        mismatch = [v for v in violations if "not in" in v and "mirror" in v]
        self.assertEqual(mismatch, [], f"Unexpected mismatch violations: {mismatch}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
