#!/usr/bin/env python3
"""gate-outbox — no direct Kafka producer calls outside the outbox relay.

Scans Python source files for direct use of Kafka producer APIs
(AIOKafkaProducer, KafkaProducer, producer.send, .produce) outside the
module paths declared as allowedPaths in the policy file.

The outbox pattern requires all domain events to be written to the DB outbox
table first, then relayed by the outbox worker — never published inline.

Policy: governance/outbox-policy.json
  mode: "baseline-pending" | "ratchet"
  knownUnhandled: ["path/to/file.py:line", ...]
  allowedPaths: ["app/events/outbox_relay.py", ...]   # legitimate relay modules

Usage:
  gate_outbox.py [root] [--report]
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_gate_lib import Finding, load_policy, run_gate, scan_py_files  # noqa: E402

GATE = "gate-outbox"
POLICY_NAME = "outbox"

# Direct producer API calls that bypass the outbox.
PRODUCER_RE = re.compile(
    r"AIOKafkaProducer\s*\(|KafkaProducer\s*\(|"
    r"producer\s*\.\s*send\s*\(|"
    r"\bproduce\s*\(\s*['\"]"
)

# Skip the gate script itself and known test helpers.
SKIP_SELF = re.compile(r"gate_outbox\.py|test_gate_outbox\.py|event_gate_lib\.py")


def _rel(root: str, path: str) -> str:
    try:
        return os.path.relpath(path, root)
    except ValueError:
        return path


def scan(root: str, allowed_paths: list) -> list:
    findings: list[Finding] = []
    allowed = {p.replace("\\", "/").lstrip("./") for p in (allowed_paths or [])}
    for path in scan_py_files(root):
        rel = _rel(root, path).replace("\\", "/")
        if SKIP_SELF.search(rel):
            continue
        rel_stripped = rel.lstrip("./")
        if any(rel_stripped == a or rel_stripped.endswith("/" + a) for a in allowed):
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            if PRODUCER_RE.search(line):
                findings.append(Finding(
                    path=rel,
                    line=lineno,
                    text=line.rstrip(),
                    detail=(
                        "direct Kafka producer call outside the outbox relay. "
                        "Write to the outbox table instead, or add to allowedPaths."
                    ),
                ))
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
    allowed = policy.get("allowedPaths") or []
    findings = scan(root, allowed)
    return run_gate(GATE, findings, policy, report_only=report_only)


if __name__ == "__main__":
    sys.exit(main())
