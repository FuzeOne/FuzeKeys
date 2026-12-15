#!/usr/bin/env python3
"""gate-event-envelope — enforce envelope v2 on all Python event schemas.

Scans Python source files for event-producing code that uses a v1-style
envelope: a dict or class construction that sets `event_type` / `eventType`
without also setting the v2 required fields (event_id / eventId,
aggregate_type / aggregateType, aggregate_id / aggregateId,
aggregate_version / aggregateVersion).

The policy file (governance/event-envelope-policy.json) controls whether
findings fail the gate (`mode: ratchet`) or just warn (`mode: baseline-pending`).

Usage:
  gate_event_envelope.py [root] [--report]
  --report  print findings and suggested baseline, always exit 0
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_gate_lib import Finding, load_policy, run_gate, scan_py_files  # noqa: E402

GATE = "gate-event-envelope"
POLICY_NAME = "event-envelope"

# Patterns indicating a v1-style event_type field without envelope v2 context.
# A line that sets event_type (string key or class attribute) without being part
# of a proper v2 envelope class is flagged.
EVENT_TYPE_SET = re.compile(r"""["']event_type["']\s*[:=]|event_type\s*=\s*["']""")

# v2 envelope field names (camel and snake)
V2_FIELDS = re.compile(
    r"event_id|eventId|aggregate_type|aggregateType|aggregate_id|aggregateId"
    r"|aggregate_version|aggregateVersion"
)

# Files / directories that are canonical v2 implementations — skip them.
SKIP_PATHS = re.compile(r"(schemas\.py|envelope\.py|event_gate_lib\.py|gate_event_envelope\.py)")


def _rel(root: str, path: str) -> str:
    try:
        return os.path.relpath(path, root)
    except ValueError:
        return path


def _file_has_v2(text: str) -> bool:
    return bool(V2_FIELDS.search(text))


def scan(root: str) -> list:
    findings: list[Finding] = []
    for path in scan_py_files(root):
        rel = _rel(root, path)
        if SKIP_PATHS.search(rel.replace("\\", "/")):
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        full_text = "".join(lines)
        if not EVENT_TYPE_SET.search(full_text):
            continue
        if _file_has_v2(full_text):
            continue
        # File uses event_type but has no v2 envelope fields — flag first occurrence.
        for lineno, line in enumerate(lines, 1):
            if EVENT_TYPE_SET.search(line):
                findings.append(Finding(
                    path=rel,
                    line=lineno,
                    text=line.rstrip(),
                    detail=(
                        "event_type set without envelope v2 fields "
                        "(event_id, aggregate_type, aggregate_id, aggregate_version). "
                        "Migrate to envelope v2 or add to knownUnhandled."
                    ),
                ))
                break  # one finding per file
    return findings


def main(argv: list = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    root = "."
    report_only = False
    for arg in argv:
        if arg == "--report":
            report_only = True
        elif not arg.startswith("-"):
            root = arg
    policy = load_policy(root, POLICY_NAME)
    findings = scan(root)
    return run_gate(GATE, findings, policy, report_only=report_only)


if __name__ == "__main__":
    sys.exit(main())
