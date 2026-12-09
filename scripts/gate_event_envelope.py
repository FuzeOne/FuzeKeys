#!/usr/bin/env python3
"""gate-event-envelope — every registered topic's schema is on envelope v2.

Checks:
  E1. The EventEnvelope class in the declared schema module defines all required
      v2 fields: event_id, event_type, aggregate_type, aggregate_id,
      aggregate_version, occurred_at, payload.
  E2. Every event type declared in data-contract.json (consumes + emits) has a
      corresponding entry in the EventType enum in the schema module.
  E3. No event type in the EventType enum is undeclared in data-contract.json
      (prevents silent orphans).

Policy: governance/event-envelope-policy.json
  mode: baseline-pending | ratchet
  knownUnhandled: list of finding keys (shrink-only)

Usage:
  python scripts/gate_event_envelope.py [root] [--report]
"""
from __future__ import annotations
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib

POLICY_PATH = "governance/event-envelope-policy.json"
CONTRACT_PATH = "data-contract.json"

V2_FIELDS = {
    "event_id", "event_type", "aggregate_type",
    "aggregate_id", "aggregate_version", "occurred_at", "payload",
}

# Matches a class field: leading whitespace + identifier + colon or equals
FIELD_RE = re.compile(r"^\s+([A-Za-z_]\w*)\s*[:=]")
CLASS_RE = re.compile(r"^class\s+([A-Za-z_]\w*)")
ENUM_VALUE_RE = re.compile(r'^\s+[A-Z_]+\s*=\s*["\']([^"\']+)["\']')


def _load_contract(root: str) -> dict:
    path = os.path.join(root, CONTRACT_PATH)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _extract_envelope_fields(schema_path: str) -> set[str]:
    """Return field names defined in the EventEnvelope class."""
    fields: set[str] = set()
    inside = False
    try:
        with open(schema_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = CLASS_RE.match(line)
                if m:
                    inside = m.group(1) == "EventEnvelope"
                    continue
                if not inside:
                    continue
                fm = FIELD_RE.match(line)
                if fm:
                    name = fm.group(1)
                    # skip decorator lines caught by the regex (e.g. @model_validator)
                    if not name.startswith("_") and name not in ("def", "class", "model_config"):
                        fields.add(name)
    except OSError:
        pass
    return fields


def _extract_event_types(schema_path: str) -> set[str]:
    """Return event type string values from the EventType enum."""
    types: set[str] = set()
    inside = False
    try:
        with open(schema_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = CLASS_RE.match(line)
                if m:
                    inside = m.group(1) == "EventType"
                    continue
                if not inside:
                    continue
                em = ENUM_VALUE_RE.match(line)
                if em:
                    types.add(em.group(1))
    except OSError:
        pass
    return types


def _schema_path(root: str, contract: dict) -> str | None:
    """Find the Python schema file from consumes/emits entries."""
    for entry in contract.get("consumes", []) + contract.get("emits", []):
        schema = entry.get("schema", "")
        if "#" in schema:
            schema = schema.split("#")[0]
        if schema.endswith(".py"):
            return os.path.join(root, schema)
    return None


def check(root: str) -> list[str]:
    findings: list[str] = []
    contract = _load_contract(root)

    schema_path = _schema_path(root, contract)
    if schema_path is None:
        return []  # no events declared — nothing to check

    rel = os.path.relpath(schema_path, root)

    # E1: envelope v2 fields
    envelope_fields = _extract_envelope_fields(schema_path)
    if not envelope_fields:
        findings.append(f"E1:EventEnvelope class not found in {rel}")
    else:
        for field in sorted(V2_FIELDS - envelope_fields):
            findings.append(f"E1:{rel}:EventEnvelope missing v2 field '{field}'")

    # E2/E3: event type cross-check
    declared_types = {
        e["eventType"]
        for e in (contract.get("consumes", []) + contract.get("emits", []))
        if "eventType" in e
    }
    schema_types = _extract_event_types(schema_path)

    for et in sorted(declared_types - schema_types):
        findings.append(f"E2:{et} declared in data-contract.json but missing from EventType enum")
    for et in sorted(schema_types - declared_types):
        findings.append(f"E3:{et} in EventType enum but not declared in data-contract.json")

    return findings


def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    root = "."
    report_only = False
    for arg in argv:
        if arg == "--report":
            report_only = True
        elif not arg.startswith("-"):
            root = arg

    policy = lib.load_policy(os.path.join(root, POLICY_PATH))
    findings = check(root)
    rc = lib.apply_ratchet(findings, policy, "gate-event-envelope", report_only=report_only)
    if not findings:
        print("gate-event-envelope: OK")
    return rc


if __name__ == "__main__":
    sys.exit(main())
