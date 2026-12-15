#!/usr/bin/env python3
"""gate-event-envelope — every registered topic's schema uses envelope v2.

Standard: governance/data-consistency-standard.md §3.
Policy:   governance/event-envelope-policy.json
          (seeded: mode=baseline-pending, knownUnhandled=[])

WHAT IS CHECKED

  E1  When data-contract.json declares a consumerRuntime block, it must claim
      envelope == "v2" and schemaVersion >= 2.

  E2  Topics in data-contract.json consumes[] + emits[] and topics in any Python
      EventType enum must agree (parity).  A topic consumed/emitted but absent from
      the enum, or an enum value with no contract entry, is an inventory gap.

  E3  Any Python class whose name contains "Envelope" must declare the five v2
      required fields: event_id/eventId, aggregate_type/aggregateType,
      aggregate_id/aggregateId, aggregate_version/aggregateVersion,
      occurred_at/occurredAt.

Each finding has a stable key (used by the ratchet policy).  In baseline-pending
mode (the seeded default) all findings warn and exit 0; in ratchet mode new findings
fail immediately.

Usage:
  gate_event_envelope.py [root]           -- enforcing (exit 1 on new violations)
  gate_event_envelope.py [root] --report  -- report all, suggest baseline, exit 0
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
from typing import Any, Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_gate_lib import apply_policy, git_ls_py_files, load_policy

GATE = "event-envelope"

# v2 required field groups: (canonical_snake_name, {snake, camelCase})
_V2_GROUPS: List[tuple] = [
    ("event_id",          frozenset({"event_id", "eventId"})),
    ("aggregate_type",    frozenset({"aggregate_type", "aggregateType"})),
    ("aggregate_id",      frozenset({"aggregate_id", "aggregateId"})),
    ("aggregate_version", frozenset({"aggregate_version", "aggregateVersion"})),
    ("occurred_at",       frozenset({"occurred_at", "occurredAt"})),
]

PRUNE_DIRS = {
    ".git", "node_modules", "dist", "build", ".venv", "venv",
    "vendor", "__pycache__", "coverage", ".next",
}


def _load_contract(root: str) -> Dict[str, Any]:
    path = os.path.join(root, "data-contract.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _class_fields(source: str, name_pattern: str) -> List[frozenset]:
    """Return one frozenset of annotated field names per matching class."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    result = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        if not re.search(name_pattern, node.name, re.I):
            continue
        fields: set = set()
        for child in ast.walk(node):
            if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
                fields.add(child.target.id)
        result.append(frozenset(fields))
    return result


def _enum_string_values(source: str, name_pattern: str = r"EventType") -> List[str]:
    """Extract string constant values from an Enum class."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    values: List[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        if not re.search(name_pattern, node.name, re.I):
            continue
        for child in node.body:
            if isinstance(child, ast.Assign):
                for t in child.targets:
                    if isinstance(t, ast.Name):
                        if isinstance(child.value, ast.Constant) and isinstance(
                            child.value.value, str
                        ):
                            values.append(child.value.value)
    return values


def _envelope_schema_files(root: str, contract: Dict[str, Any]) -> List[str]:
    """Find Python files likely to contain EventEnvelope class definitions."""
    candidates: List[str] = []

    # Try the entrypoint's directory first
    runtime = contract.get("consumerRuntime", {})
    ep = runtime.get("entrypoint", "")
    if ep and "#" in ep:
        ep_path = ep.split("#")[0]
        ep_abs = os.path.join(root, ep_path)
        ep_dir = os.path.dirname(ep_abs)
        schema_candidate = os.path.join(ep_dir, "schemas.py")
        if os.path.isfile(schema_candidate):
            candidates.append(schema_candidate)

    # Fallback: any tracked *.py file under an events/ directory
    for f in git_ls_py_files(root):
        if re.search(r"events?[/\\]schemas?\.py$", f, re.I):
            if f not in candidates:
                candidates.append(f)

    return candidates


def check(root: str) -> List[Tuple[str, str]]:
    """Scan root and return (key, description) findings."""
    findings: List[Tuple[str, str]] = []
    contract = _load_contract(root)

    # E1 — consumerRuntime must declare v2
    runtime = contract.get("consumerRuntime")
    if runtime:
        env_ver = runtime.get("envelope", "")
        schema_ver = runtime.get("schemaVersion", 0)
        if env_ver and env_ver != "v2":
            findings.append((
                "E1:envelope-version",
                f"data-contract.json consumerRuntime.envelope is '{env_ver}', "
                "expected 'v2' (data-consistency-standard §3)",
            ))
        if schema_ver and int(schema_ver) < 2:
            findings.append((
                "E1:schema-version",
                f"data-contract.json consumerRuntime.schemaVersion is {schema_ver}, "
                "expected >= 2 (envelope v2 standard)",
            ))

    # E2 — topic parity between data-contract and Python schema
    contract_topics: set = set()
    for entry in contract.get("consumes", []):
        t = entry.get("eventType", "")
        if t:
            contract_topics.add(t)
    for entry in contract.get("emits", []):
        t = entry.get("eventType", "")
        if t:
            contract_topics.add(t)

    schema_files = _envelope_schema_files(root, contract)
    enum_topics: set = set()
    for sf in schema_files:
        try:
            with open(sf, encoding="utf-8", errors="ignore") as fh:
                src = fh.read()
        except OSError:
            continue
        enum_topics |= set(_enum_string_values(src, r"EventType"))

    # Check parity whenever we have schema files to look at, even if enum is
    # empty — an empty enum while the contract lists topics IS the violation.
    if schema_files and contract_topics:
        for t in sorted(contract_topics - enum_topics):
            findings.append((
                f"E2:contract-not-in-enum:{t}",
                f"Topic '{t}' is in data-contract.json but missing from the "
                "Python EventType enum — the contract and the code are out of sync",
            ))
    if schema_files and enum_topics:
        for t in sorted(enum_topics - contract_topics):
            findings.append((
                f"E2:enum-not-in-contract:{t}",
                f"Topic '{t}' is in the Python EventType enum but not declared "
                "in data-contract.json consumes[]/emits[]",
            ))

    # E3 — EventEnvelope class must declare all v2 fields
    for sf in schema_files:
        try:
            with open(sf, encoding="utf-8", errors="ignore") as fh:
                src = fh.read()
        except OSError:
            continue
        field_sets = _class_fields(src, r"Envelope")
        rel = os.path.relpath(sf, root)
        for fields in field_sets:
            for canonical, group in _V2_GROUPS:
                if not (fields & group):
                    findings.append((
                        f"E3:missing-field:{canonical}:{rel}",
                        f"{rel}: EventEnvelope missing v2 required field "
                        f"'{canonical}' (or its camelCase alias) — "
                        "envelope v2 standard requires all aggregate* + occurredAt",
                    ))

    return findings


def main() -> int:
    args = sys.argv[1:]
    root = "."
    report_mode = False
    for a in args:
        if a == "--report":
            report_mode = True
        elif not a.startswith("-"):
            root = a

    policy = load_policy(root, GATE)
    findings = check(root)
    return apply_policy(policy, findings, GATE, report_mode=report_mode)


if __name__ == "__main__":
    sys.exit(main())
