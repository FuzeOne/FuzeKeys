#!/usr/bin/env python3
"""gate-idempotent-consumer — no raw Kafka consumer calls outside the runtime.

Scans Python source files for direct use of raw Kafka consumer APIs
(AIOKafkaConsumer, KafkaConsumer) outside the module paths declared as
allowedPaths in the policy file.

The idempotent-consumer standard (data-consistency-standard.md §4) requires
all Kafka consumers to go through the shared consumer runtime, which provides
inbox deduplication, aggregate-version ordering, and dead-lettering. Raw
consumer calls bypass these guarantees.

Policy: governance/idempotent-consumer-policy.json
  mode: "baseline-pending" | "ratchet"
  knownUnhandled: ["path/to/file.py:line", ...]
  allowedPaths: ["app/events/consumer_runtime.py", ...]  # the shared runtime

Usage:
  gate_idempotent_consumer.py [root] [--report]
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_gate_lib import Finding, load_policy, run_gate, scan_py_files  # noqa: E402

GATE = "gate-idempotent-consumer"
POLICY_NAME = "idempotent-consumer"

# Raw consumer API calls that bypass the shared runtime.
CONSUMER_RE = re.compile(
    r"AIOKafkaConsumer\s*\(|KafkaConsumer\s*\(|"
    r"consumer\s*\.\s*run\s*\("
)

SKIP_SELF = re.compile(
    r"gate_idempotent_consumer\.py|test_gate_idempotent_consumer\.py|event_gate_lib\.py"
)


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
            if CONSUMER_RE.search(line):
                findings.append(Finding(
                    path=rel,
                    line=lineno,
                    text=line.rstrip(),
                    detail=(
                        "raw Kafka consumer call outside the shared runtime. "
                        "Use the shared consumer runtime for inbox deduplication "
                        "and aggregate-version ordering, or add to allowedPaths."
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
