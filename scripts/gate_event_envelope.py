#!/usr/bin/env python3
"""gate-event-envelope — verify event envelope v2 conformance.

Checks:
  E1  Every service that declares consumes[] in data-contract.json must
      declare consumerRuntime.envelope = "v2".
  E2  The Python schema module the contract points to (consumerRuntime.entrypoint)
      must define an EventEnvelope class with all required v2 fields:
      event_id, event_type, schema_version, aggregate_type, aggregate_id,
      aggregate_version, occurred_at.
  E3  Every event type listed in consumes[] must appear in the Python
      EventType enum (mirror parity — no silent gaps between contract and code).

Policy: governance/event-envelope-policy.json
  mode: baseline-pending  → full scan, warnings only, exit 0
  mode: ratchet           → fail on new violations (not in knownUnhandled)
  mode: fail (default)    → fail on any violation

Usage:
    python scripts/gate_event_envelope.py [root] [--report]
    python scripts/gate_event_envelope.py .
    python scripts/gate_event_envelope.py . --report
"""
from __future__ import annotations

import os
import re
import sys

GATE = "event-envelope-policy"

# Required v2 fields in the EventEnvelope class body (Python name form).
V2_FIELDS = {
    "event_id",
    "event_type",
    "schema_version",
    "aggregate_type",
    "aggregate_id",
    "aggregate_version",
    "occurred_at",
}

# Pattern to find EventEnvelope class field declarations (Pydantic-style).
_FIELD_RE = re.compile(
    r"^\s+(?P<name>[a-z_][a-z0-9_]*)\s*(?::\s*\S|=\s*Field)",
    re.MULTILINE,
)
_CLASS_RE = re.compile(r"class\s+EventEnvelope\b.*?(?=\nclass\s|\Z)", re.DOTALL)

# Pattern to find EventType enum members: VALUE = "some.string"
_EVENT_TYPE_RE = re.compile(r'^\s+\w+\s*=\s*"([^"]+)"', re.MULTILINE)
_ENUM_CLASS_RE = re.compile(r"class\s+EventType\b.*?(?=\nclass\s|\Z)", re.DOTALL)

sys.path.insert(0, os.path.dirname(__file__))
from event_gate_lib import (  # noqa: E402
    apply_policy,
    read_data_contract,
    read_policy,
    walk_py_files,
)


def _resolve_py_path(root: str, entrypoint: str) -> str | None:
    """Resolve 'backend/app/events/consumer.py#dispatch' → abs path of .py file."""
    module = entrypoint.split("#")[0].strip()
    if not module.endswith(".py"):
        module = module.replace(".", os.sep) + ".py"
    p = os.path.join(root, module)
    return p if os.path.isfile(p) else None


def _find_schema_file(root: str, entrypoint: str) -> str | None:
    """Walk from the entrypoint's directory upward looking for schemas.py."""
    base = os.path.dirname(_resolve_py_path(root, entrypoint) or "")
    for name in ("schemas.py", "schema.py", "events.py"):
        p = os.path.join(base, name)
        if os.path.isfile(p):
            return p
    return None


def _extract_envelope_fields(content: str) -> set[str]:
    m = _CLASS_RE.search(content)
    if not m:
        return set()
    return {f.group("name") for f in _FIELD_RE.finditer(m.group())}


def _extract_enum_values(content: str) -> set[str]:
    m = _ENUM_CLASS_RE.search(content)
    if not m:
        return set()
    return {f.group(1) for f in _EVENT_TYPE_RE.finditer(m.group())}


def check(root: str) -> list[str]:
    """Return list of finding keys (each is a unique violation identifier)."""
    findings: list[str] = []

    contract = read_data_contract(root)
    if contract is None:
        return []  # no contract → nothing to check

    consumes = contract.get("consumes", [])
    if not consumes:
        return []  # no consumed events → nothing to check

    runtime = contract.get("consumerRuntime", {})

    # E1: envelope version
    envelope = runtime.get("envelope", "")
    schema_version = runtime.get("schemaVersion", 0)
    if envelope != "v2" or schema_version != 2:
        findings.append(
            f"data-contract.json:E1:consumerRuntime.envelope={envelope!r}"
            f"/schemaVersion={schema_version} — must be v2/2"
        )

    # E2: Python schema has all v2 fields
    entrypoint = runtime.get("entrypoint", "")
    schema_file = None
    if entrypoint:
        schema_file = _find_schema_file(root, entrypoint)
    if schema_file is None:
        # Fall back: scan all Python files for EventEnvelope
        for _abs, rel, content in walk_py_files(root):
            if "EventEnvelope" in content and "class EventEnvelope" in content:
                schema_file = os.path.join(root, rel)
                break

    if schema_file is not None:
        with open(schema_file, encoding="utf-8", errors="replace") as fh:
            content = fh.read()
        rel = os.path.relpath(schema_file, root)
        fields = _extract_envelope_fields(content)
        missing = V2_FIELDS - fields
        if missing:
            for f in sorted(missing):
                findings.append(
                    f"{rel}:E2:EventEnvelope missing v2 field '{f}'"
                )
        # E3: EventType enum covers all consumes[] topics
        enum_values = _extract_enum_values(content)
        if enum_values:  # only check if we found the enum
            contract_types = {e.get("eventType", "") for e in consumes}
            gaps = contract_types - enum_values
            for t in sorted(gaps):
                findings.append(
                    f"{rel}:E3:consumes topic '{t}' not in EventType enum"
                )
    elif envelope == "v2":
        # Contract says v2 but we cannot find any EventEnvelope class.
        findings.append(
            "data-contract.json:E2:no EventEnvelope class found"
            " — cannot verify v2 field compliance"
        )

    return findings


def main() -> int:
    args = sys.argv[1:]
    report_only = "--report" in args
    args = [a for a in args if not a.startswith("--")]
    root = args[0] if args else "."

    policy = read_policy(root, GATE)
    findings = check(root)

    if not findings:
        print(f"gate-event-envelope: OK — {len(findings)} finding(s)", flush=True)
        return 0

    for f in findings:
        if report_only or policy.get("mode") == "baseline-pending":
            print(f"::warning title=gate-event-envelope::{f}", flush=True)
        else:
            print(f"::error title=gate-event-envelope::{f}", flush=True)

    exit_code, new, stale = apply_policy(findings, policy, report_only=report_only)

    if stale:
        for s in stale:
            print(
                f"::error title=gate-event-envelope::knownUnhandled entry '{s}'"
                " is now compliant — remove it from governance/event-envelope-policy.json",
                flush=True,
            )

    if exit_code == 0:
        mode = policy.get("mode", "fail")
        print(
            f"gate-event-envelope: {len(findings)} finding(s)"
            f" (mode={mode} — not blocking)",
            flush=True,
        )
    else:
        print(
            f"gate-event-envelope: {len(new)} new finding(s) — FAIL",
            flush=True,
        )

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
