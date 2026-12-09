#!/usr/bin/env python3
"""gate-event-envelope — enforce the event envelope v2 standard.

Every registered topic's Python schema must carry the four envelope v2 fields:
  event_id / eventId
  aggregate_type / aggregateType
  aggregate_id / aggregateId
  aggregate_version / aggregateVersion

The gate scans Python schema files (files matching *events/schemas.py or
*event*schema*.py) for class bodies and reports any that look like an event
envelope but are missing required v2 fields.

Policy: governance/event-envelope-policy.json

  mode: baseline-pending   Full scan; warns; suggests baseline; exits 0.
  mode: ratchet            Fails on new violations not in knownUnhandled.

Usage:
    gate_event_envelope.py [root]            # enforcing
    gate_event_envelope.py [root] --report   # report-only, always exits 0
Exit 0 = clean (or baseline-pending); 1 = violation.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib  # noqa: E402

POLICY_FILE = "event-envelope-policy.json"
GATE_NAME = "gate-event-envelope"

# Required v2 envelope fields (snake_case or camelCase forms)
V2_FIELDS = [
    re.compile(r"\bevent_id\b|\"event_id\"|'event_id'|eventId"),
    re.compile(r"\baggregate_type\b|\"aggregate_type\"|'aggregate_type'|aggregateType"),
    re.compile(r"\baggregate_id\b|\"aggregate_id\"|'aggregate_id'|aggregateId"),
    re.compile(r"\baggregate_version\b|\"aggregate_version\"|'aggregate_version'|aggregateVersion"),
]

# Files that look like event schema definitions
SCHEMA_PATTERNS = (
    "*events/schemas.py",
    "*event*schemas.py",
    "*event*schema.py",
)

# A file contains an envelope definition if it declares a class with 'Envelope' in
# the name, or defines a field called 'event_id'/'eventId' alongside aggregate fields.
ENVELOPE_CLASS_RE = re.compile(r"class\s+\w*[Ee]nvelope\w*\s*[\(:]")
EVENT_ID_RE = re.compile(r"\bevent_id\b|eventId")


def _has_v2_fields(content: str) -> bool:
    """Return True if the content contains all four v2 envelope fields."""
    return all(pat.search(content) for pat in V2_FIELDS)


def scan_schema_files(root: str) -> list[str]:
    """Return a list of schema-file findings (files missing v2 fields)."""
    findings: list[str] = []
    all_files = lib.git_ls_files(root)
    schema_files = [
        f for f in all_files
        if (
            "events" in f and "schema" in f and f.endswith(".py")
            or f.endswith("events/schemas.py")
            or ("event" in os.path.basename(f) and "schema" in os.path.basename(f) and f.endswith(".py"))
        )
    ]
    for rel in schema_files:
        abs_path = os.path.join(root, rel)
        try:
            with open(abs_path, encoding="utf-8") as fh:
                content = fh.read()
        except OSError:
            continue
        # Only check files that appear to define an envelope schema
        if not (ENVELOPE_CLASS_RE.search(content) or EVENT_ID_RE.search(content)):
            continue
        if not _has_v2_fields(content):
            findings.append(rel)
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=".", help="repo root")
    parser.add_argument("--report", action="store_true",
                        help="report-only mode — always exits 0")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)

    policy = lib.load_policy(root, POLICY_FILE)
    findings = scan_schema_files(root)

    if args.report:
        total = len(findings)
        print(f"{GATE_NAME}: {total} schema file(s) checked for envelope v2 compliance")
        for f in findings:
            print(f"  missing v2 fields: {f}")

    return lib.emit_findings(GATE_NAME, findings, policy, report_only=args.report)


if __name__ == "__main__":
    sys.exit(main())
