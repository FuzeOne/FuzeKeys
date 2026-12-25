#!/usr/bin/env python3
"""gate-idempotent-consumer — no raw Kafka consumer patterns outside the runtime.

Scans Python files for raw Kafka consumer patterns that bypass the shared
idempotent-consumer runtime.

Violation patterns:
  AIOKafkaConsumer(
  KafkaConsumer(
  consumer.run(
  kafka.consumer(
  from_consumer_group(

A file is EXEMPT if its relative path starts with any entry in
policy.get("runtimePackagePaths", []).

Violation key format: "relpath/file.py:42" (line number)

Policy file: governance/idempotent-consumer-policy.json

Usage: gate_idempotent_consumer.py [root] [--report]
  root      repository root to scan (default: current directory)
  --report  print all findings and suggest a baseline, exit 0 always
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from typing import List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.event_gate_lib import (  # noqa: E402
    apply_findings,
    load_policy,
    rel,
    tracked_files,
)

GATE = "idempotent-consumer"

VIOLATION_PATTERNS = [
    re.compile(r'\bAIOKafkaConsumer\s*\('),
    re.compile(r'\bKafkaConsumer\s*\('),
    re.compile(r'\bconsumer\.run\s*\('),
    re.compile(r'\bkafka\.consumer\s*\('),
    re.compile(r'\bfrom_consumer_group\s*\('),
]

_PRUNE = {
    ".git", "node_modules", "dist", "build", ".venv", "venv",
    "__pycache__", "coverage", ".next", ".turbo", ".cache", "target",
}


def _is_exempt(rel_path: str, runtime_package_paths: List[str]) -> bool:
    for prefix in runtime_package_paths:
        if rel_path.startswith(prefix):
            return True
    return False


def scan_file(path: str, root: str, runtime_package_paths: List[str]) -> List[str]:
    """Scan a single Python file. Returns list of violation keys."""
    rel_path = rel(root, path)
    if _is_exempt(rel_path, runtime_package_paths):
        return []

    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return []

    findings: List[str] = []
    for lineno, line in enumerate(lines, start=1):
        for pattern in VIOLATION_PATTERNS:
            if pattern.search(line):
                findings.append(f"{rel_path}:{lineno}")
                break  # one finding per line
    return findings


def scan(root: str, policy: dict) -> List[str]:
    """Scan all tracked Python files under root. Returns list of violation keys."""
    runtime_package_paths: List[str] = policy.get("runtimePackagePaths", [])
    py_files = tracked_files(root, "*.py")
    findings: List[str] = []
    for path in py_files:
        rel_path = rel(root, path)
        parts = set(rel_path.split("/"))
        if parts & _PRUNE:
            continue
        findings.extend(scan_file(path, root, runtime_package_paths))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="gate-idempotent-consumer: no raw Kafka consumer outside runtime"
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=".",
        help="Repository root to scan (default: current directory)",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Print all findings and suggest a baseline, exit 0",
    )
    args = parser.parse_args()
    root = os.path.abspath(args.root)

    policy = load_policy(root, "idempotent-consumer")
    findings = scan(root, policy)
    return apply_findings(findings, policy, GATE, report_only=args.report)


if __name__ == "__main__":
    sys.exit(main())
