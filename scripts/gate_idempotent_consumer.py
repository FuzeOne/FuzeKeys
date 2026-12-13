#!/usr/bin/env python3
"""gate-idempotent-consumer — no raw Kafka consumer outside the shared runtime.

Data-consistency standard §4: every consumer MUST be built on the shared
consumer runtime (which provides inbox dedupe, version guard and dead-letter
handling). Direct use of raw Kafka consumer APIs bypasses those guarantees.

This gate scans Python files for raw consumer instantiation patterns and flags
any that fall outside the allowed runtime package paths declared in the policy.

Flagged patterns (outside allowed paths):
  AIOKafkaConsumer(   — aiokafka raw consumer
  KafkaConsumer(      — kafka-python raw consumer
  consumer.run(       — a raw consumer loop driver
  kafka.consumer(     — kafka module raw consumer

Policy file: governance/idempotent-consumer-policy.json
  mode: "baseline-pending"  scan + warn + exit 0
  mode: "ratchet"           enforce; new violations outside knownUnhandled fail
  runtimePaths: [...]       file prefixes whose raw usage is the runtime itself

Usage:
  python scripts/gate_idempotent_consumer.py [root] [--report]

Exit codes: 0 = pass   1 = violation
"""
from __future__ import annotations

import os
import re
import sys
from typing import List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib  # noqa: E402

POLICY_REL = "governance/idempotent-consumer-policy.json"
LABEL = "gate-idempotent-consumer"

# Patterns that indicate raw Kafka consumer usage.
CONSUMER_PATTERNS: List[re.Pattern] = [
    re.compile(r"\bAIOKafkaConsumer\s*\("),
    re.compile(r"\bKafkaConsumer\s*\("),
    re.compile(r"\bconsumer\.run\s*\("),
    re.compile(r"\bkafka\.consumer\s*\("),
    re.compile(r"\bConsumer\s*\(\s*['\"][^'\"]+['\"]\s*,"),  # confluent-kafka Consumer("topic",
]


def _is_allowed(path: str, root: str, runtime_paths: List[str]) -> bool:
    if not runtime_paths:
        return False
    rel = os.path.relpath(path, root)
    for rp in runtime_paths:
        norm_rel = rel.replace("\\", "/")
        norm_rp = rp.replace("\\", "/").rstrip("/")
        if norm_rel == norm_rp or norm_rel.startswith(norm_rp + "/"):
            return True
    return False


def scan_raw_consumers(root: str, policy: dict) -> List[str]:
    """Return finding strings for raw consumer calls outside allowed paths."""
    runtime_paths: List[str] = policy.get("runtimePaths", [])
    findings: List[str] = []
    for path in lib.tracked_py_files(root):
        if _is_allowed(path, root, runtime_paths):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            for pat in CONSUMER_PATTERNS:
                if pat.search(line):
                    rel = os.path.relpath(path, root)
                    findings.append(f"{rel}:{lineno}:raw-kafka-consumer")
                    break
    return findings


def run(root: str = ".", report_mode: bool = False) -> int:
    policy_path = os.path.join(root, POLICY_REL)
    policy = lib.load_policy(policy_path)
    findings = scan_raw_consumers(root, policy)
    return lib.report_and_exit(findings, policy, LABEL, report_mode=report_mode)


def main() -> int:
    args = sys.argv[1:]
    report_mode = "--report" in args
    args = [a for a in args if not a.startswith("--")]
    root = args[0] if args else "."
    return run(root, report_mode=report_mode)


if __name__ == "__main__":
    sys.exit(main())
