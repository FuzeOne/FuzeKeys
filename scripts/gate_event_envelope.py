#!/usr/bin/env python3
"""gate-event-envelope — verify every registered topic is on envelope v2.

Envelope v2 required fields (camelCase on the wire, snake_case in Pydantic):
  eventId / event_id
  eventType / event_type
  schemaVersion / schema_version
  aggregateType / aggregate_type
  aggregateId / aggregate_id
  aggregateVersion / aggregate_version
  occurredAt / occurred_at

Also checks topic-list parity: the Python event type enum must match the
consumed/emitted topics declared in data-contract.json (when present).

Policy file: governance/event-envelope-policy.json
  mode: "baseline-pending"  scan + warn + exit 0
  mode: "ratchet"           enforce; new violations fail immediately

Usage:
  python scripts/gate_event_envelope.py [root] [--report]

  --report  Always exits 0 (dry-run / suggested-baseline step).

Exit codes: 0 = pass   1 = violation
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib  # noqa: E402

POLICY_REL = "governance/event-envelope-policy.json"
LABEL = "gate-event-envelope"

# Envelope v2 required field names (snake_case; camelCase aliases checked too).
V2_FIELDS = {
    "event_id",
    "event_type",
    "schema_version",
    "aggregate_type",
    "aggregate_id",
    "aggregate_version",
    "occurred_at",
}
V2_CAMEL = {
    "eventId",
    "eventType",
    "schemaVersion",
    "aggregateType",
    "aggregateId",
    "aggregateVersion",
    "occurredAt",
}

# Regex to find class definitions whose name contains "Envelope".
CLASS_RE = re.compile(r"^class\s+(\w*[Ee]nvelope\w*)\s*[\(:]", re.MULTILINE)
# Regex to find field declarations (Pydantic-style: `name: Type` or `name =`).
FIELD_DECL_RE = re.compile(r"^\s{4}(\w+)\s*(?::|=)", re.MULTILINE)


def _extract_class_body(source: str, class_start: int) -> str:
    """Return the lines belonging to a class starting at class_start."""
    lines = source[class_start:].splitlines()
    body_lines = []
    in_class = False
    for line in lines:
        if not in_class:
            in_class = True
            body_lines.append(line)
            continue
        # Class ends when a non-blank, non-indented line appears.
        if line and not line[0].isspace():
            break
        body_lines.append(line)
    return "\n".join(body_lines)


def _strip_comments(source: str) -> str:
    """Strip Python line comments and string literals from source (best-effort)."""
    lines = []
    for line in source.splitlines():
        # Remove everything from '#' onwards, but respect strings minimally.
        # A production-quality parser would be heavier; for field-name detection
        # stripping the comment suffix is enough.
        in_str = False
        result = []
        i = 0
        while i < len(line):
            ch = line[i]
            if ch in ('"', "'"):
                in_str = not in_str
            if ch == "#" and not in_str:
                break
            result.append(ch)
            i += 1
        lines.append("".join(result))
    return "\n".join(lines)


def _class_has_v2_fields(class_body: str) -> bool:
    """Return True if the class body declares all v2 required fields."""
    # Strip comments first so a commented-out field name does not count.
    clean_body = _strip_comments(class_body)
    # Look for lines with actual field declarations: `    name: Type` or `    name =`
    declared: set = set()
    for m in re.finditer(r"^\s{2,}([a-zA-Z_]\w*)\s*(?::|=)", clean_body, re.MULTILINE):
        declared.add(m.group(1))
    for field in V2_FIELDS:
        camel = "".join(w.capitalize() if i else w for i, w in enumerate(field.split("_")))
        if field not in declared and camel not in declared:
            return False
    return True


def scan_envelope_classes(root: str) -> List[str]:
    """Return finding strings for envelope classes missing v2 fields."""
    findings: List[str] = []
    for path in lib.tracked_py_files(root):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                source = fh.read()
        except OSError:
            continue
        for m in CLASS_RE.finditer(source):
            class_name = m.group(1)
            body = _extract_class_body(source, m.start())
            if not _class_has_v2_fields(body):
                rel = os.path.relpath(path, root)
                findings.append(f"{rel}::{class_name}:not-on-envelope-v2")
    return findings


def _load_contract(root: str) -> dict:
    p = os.path.join(root, "data-contract.json")
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _find_python_event_types(root: str) -> set:
    """Collect event type strings declared in Python EventType enums."""
    types: set = set()
    # Look for string enum values like: USER_CREATED = "user.created"
    for path in lib.tracked_py_files(root):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                source = fh.read()
        except OSError:
            continue
        for m in re.finditer(r'=\s*["\']([a-z][a-z0-9._-]+)["\']', source):
            val = m.group(1)
            if "." in val:  # event type strings contain dots: user.created
                types.add(val)
    return types


def scan_topic_parity(root: str) -> List[str]:
    """Return finding strings for contract topics missing from Python enums."""
    contract = _load_contract(root)
    if not contract:
        return []
    consumed = [e.get("eventType", "") for e in contract.get("consumes", [])]
    emitted = [e.get("eventType", "") for e in contract.get("emits", [])]
    declared = set(consumed) | set(emitted)
    if not declared:
        return []
    py_types = _find_python_event_types(root)
    findings: List[str] = []
    for et in sorted(declared):
        if et and et not in py_types:
            findings.append(f"data-contract.json::topic:{et}:not-in-python-registry")
    return findings


def run(root: str = ".", report_mode: bool = False) -> int:
    policy_path = os.path.join(root, POLICY_REL)
    policy = lib.load_policy(policy_path)

    envelope_findings = scan_envelope_classes(root)
    parity_findings = scan_topic_parity(root)
    all_findings = envelope_findings + parity_findings

    if report_mode or lib.is_baseline_pending(policy):
        if all_findings:
            print(f"{LABEL} --report: {len(all_findings)} finding(s):")
            for f in all_findings:
                print(f"  {f}")
            if envelope_findings:
                print("\nEnvelope classes not on v2:")
                for f in envelope_findings:
                    print(f"  {f}")
            if parity_findings:
                print("\nTopic parity gaps:")
                for f in parity_findings:
                    print(f"  {f}")
        else:
            print(f"{LABEL} --report: all topics on envelope v2, parity OK")
        return 0

    return lib.report_and_exit(all_findings, policy, LABEL, report_mode=False)


def main() -> int:
    args = sys.argv[1:]
    report_mode = "--report" in args
    args = [a for a in args if not a.startswith("--")]
    root = args[0] if args else "."
    return run(root, report_mode=report_mode)


if __name__ == "__main__":
    sys.exit(main())
