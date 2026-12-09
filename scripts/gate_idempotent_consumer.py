#!/usr/bin/env python3
"""gate-idempotent-consumer — no raw consumer instantiation outside declared runtime paths.

Scans Python source files for raw Kafka consumer instantiation outside the
declared runtime paths in the policy file.

Patterns detected:
  AIOKafkaConsumer(
  KafkaConsumer(
  consumer.run(
  kafka.consumer(

Exempt:
  Files whose relative path starts with any entry in policy `runtimePaths`.

Policy: governance/idempotent-consumer-policy.json
  mode=baseline-pending  → warnings + exit 0
  mode=ratchet           → new findings → exit 1

CLI: gate_idempotent_consumer.py [root] [--report]
Exit 0 = pass; exit 1 = violation (ratchet mode only).
"""
from __future__ import annotations

import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from event_gate_lib import Finding, apply_policy, load_policy, scan_py_sources

GATE_NAME = "idempotent-consumer-policy"

# Raw consumer patterns
CONSUMER_PATTERNS = [
    re.compile(r"\bAIOKafkaConsumer\s*\("),
    re.compile(r"\bKafkaConsumer\s*\("),
    re.compile(r"\bconsumer\.run\s*\("),
    re.compile(r"\bkafka\.consumer\s*\("),
]


def _is_comment_line(line: str) -> bool:
    stripped = line.lstrip()
    return stripped.startswith("#")


def check_idempotent_consumer(root: str, policy: dict) -> list[Finding]:
    """Scan for raw consumer instantiation; return findings."""
    runtime_paths: list[str] = policy.get("runtimePaths") or []
    findings: list[Finding] = []

    py_files = scan_py_sources(root, exclude_tests=False)

    for rel in py_files:
        # Check if this file is in an exempt runtime path
        if any(rel.startswith(rp.rstrip("/") + "/") or rel == rp for rp in runtime_paths):
            continue

        abs_path = os.path.join(root, rel)
        try:
            with open(abs_path, encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except OSError:
            continue

        for lineno, line in enumerate(lines, 1):
            if _is_comment_line(line):
                continue
            for pattern in CONSUMER_PATTERNS:
                if pattern.search(line):
                    m = pattern.search(line)
                    matched = m.group(0).rstrip("(")
                    findings.append(Finding(
                        file=rel,
                        line=lineno,
                        text=(
                            f"raw consumer call '{matched}(' outside declared runtimePaths; "
                            f"use the shared consumer runtime (backend/app/events/consumer.py) "
                            f"or declare this path in governance/idempotent-consumer-policy.json "
                            f"runtimePaths"
                        ),
                    ))
                    break  # one finding per line

    return findings


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("-")]
    flags = {a for a in argv[1:] if a.startswith("-")}
    root = args[0] if args else "."
    report_only = "--report" in flags

    policy = load_policy(GATE_NAME, root)
    findings = check_idempotent_consumer(root, policy)
    return apply_policy(findings, policy, GATE_NAME, report_only=report_only)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
