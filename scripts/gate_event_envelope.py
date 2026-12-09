#!/usr/bin/env python3
"""gate-event-envelope — verify event-envelope v2 schema conformance.

Checks:
  E1  Every event type listed in data-contract.json `consumes` appears in a
      Python schema source (EventType enum or equivalent string).
  E2  EventEnvelope-like classes in Python schema files carry the v2 required
      fields: event_id, aggregate_type, aggregate_id, aggregate_version.

Policy: governance/event-envelope-policy.json
  mode=baseline-pending  → warnings + exit 0
  mode=ratchet           → new findings → exit 1

CLI: gate_event_envelope.py [root] [--report]
Exit 0 = pass; exit 1 = violation (ratchet mode only).

Vacuous pass: if data-contract.json is absent, nothing to check → exit 0.
"""
from __future__ import annotations

import json
import os
import re
import sys

# Allow running directly (scripts/ is not necessarily on PYTHONPATH)
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from event_gate_lib import Finding, apply_policy, load_policy, scan_py_sources

GATE_NAME = "event-envelope-policy"

# v2 required fields on the envelope class
V2_FIELDS = ("event_id", "aggregate_type", "aggregate_id", "aggregate_version")

# Pattern: class XxxEnvelope or class EventEnvelope
ENVELOPE_CLASS_RE = re.compile(r"^\s*class\s+\w*[Ee]nvelope\b", re.M)


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def check_event_envelope(root: str) -> list[Finding]:
    """Run E1 + E2 checks; return findings."""
    findings: list[Finding] = []

    # --- load data-contract.json ---
    contract_path = os.path.join(root, "data-contract.json")
    if not os.path.isfile(contract_path):
        # Vacuous pass: no contract, nothing to check
        return []

    try:
        with open(contract_path, encoding="utf-8") as f:
            contract = json.load(f)
    except Exception as exc:
        findings.append(Finding(
            file="data-contract.json",
            line=1,
            text=f"could not parse data-contract.json: {exc}",
        ))
        return findings

    consumes = contract.get("consumes") or []
    consumed_event_types = [
        str(item.get("eventType", ""))
        for item in consumes
        if isinstance(item, dict) and item.get("eventType")
    ]

    # --- gather Python schema source files ---
    py_files = scan_py_sources(root, exclude_tests=True)
    # Prefer files likely to contain schemas
    schema_files = [
        f for f in py_files
        if "schema" in f.lower() or "event" in f.lower()
    ]
    # Fall back to all py files if no schema files found
    if not schema_files:
        schema_files = py_files

    # Read all schema source text, keyed by relative path
    schema_texts: dict[str, str] = {}
    for rel in schema_files:
        abs_path = os.path.join(root, rel)
        text = _read_text(abs_path)
        if text:
            schema_texts[rel] = text

    all_schema_text = "\n".join(schema_texts.values())

    # --- E1: each consumed event type must appear in Python schema source ---
    for event_type in consumed_event_types:
        # Check the event type string itself appears in schema source
        if event_type not in all_schema_text:
            findings.append(Finding(
                file="data-contract.json",
                line=1,
                text=(
                    f"E1: consumed event type '{event_type}' not found in any "
                    f"Python schema source file"
                ),
            ))

    # --- E2: EventEnvelope-like classes must carry v2 fields ---
    for rel, text in schema_texts.items():
        if not ENVELOPE_CLASS_RE.search(text):
            continue
        # Find which v2 fields are present
        missing = [field for field in V2_FIELDS if field not in text]
        if missing:
            # Find approximate line number of the envelope class
            lines = text.splitlines()
            lineno = 1
            for i, line in enumerate(lines, 1):
                if re.match(r"\s*class\s+\w*[Ee]nvelope\b", line):
                    lineno = i
                    break
            findings.append(Finding(
                file=rel,
                line=lineno,
                text=(
                    f"E2: envelope class is missing v2 required field(s): "
                    f"{', '.join(missing)}"
                ),
            ))

    return findings


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("-")]
    flags = {a for a in argv[1:] if a.startswith("-")}
    root = args[0] if args else "."
    report_only = "--report" in flags

    policy = load_policy(GATE_NAME, root)
    findings = check_event_envelope(root)
    return apply_policy(findings, policy, GATE_NAME, report_only=report_only)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
