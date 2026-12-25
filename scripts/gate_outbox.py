#!/usr/bin/env python3
"""gate-outbox — no direct Kafka producer calls outside the transactional outbox.

Scans Python files for direct Kafka producer calls that should go through
the transactional outbox.

Violation patterns:
  KafkaProducer(
  AIOKafkaProducer(
  producer.send(
  producer.produce(
  producer.send_messages(

A file is EXEMPT if its relative path starts with any entry in
policy.get("outboxModulePaths", []).

Violation key format: "relpath/file.py:42" (line number)

Policy file: governance/outbox-policy.json

Usage: gate_outbox.py [root] [--report]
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

GATE = "outbox"

VIOLATION_PATTERNS = [
    re.compile(r'\bKafkaProducer\s*\('),
    re.compile(r'\bAIOKafkaProducer\s*\('),
    re.compile(r'\bproducer\.send\s*\('),
    re.compile(r'\bproducer\.produce\s*\('),
    re.compile(r'\bproducer\.send_messages\s*\('),
]

_PRUNE = {
    ".git", "node_modules", "dist", "build", ".venv", "venv",
    "__pycache__", "coverage", ".next", ".turbo", ".cache", "target",
}


def _is_exempt(rel_path: str, outbox_module_paths: List[str]) -> bool:
    for prefix in outbox_module_paths:
        if rel_path.startswith(prefix):
            return True
    return False


def scan_file(path: str, root: str, outbox_module_paths: List[str]) -> List[str]:
    """Scan a single Python file. Returns list of violation keys."""
    rel_path = rel(root, path)
    if _is_exempt(rel_path, outbox_module_paths):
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
    outbox_module_paths: List[str] = policy.get("outboxModulePaths", [])
    py_files = tracked_files(root, "*.py")
    findings: List[str] = []
    for path in py_files:
        rel_path = rel(root, path)
        parts = set(rel_path.split("/"))
        if parts & _PRUNE:
            continue
        findings.extend(scan_file(path, root, outbox_module_paths))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="gate-outbox: enforce transactional outbox — no direct producer calls"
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

    policy = load_policy(root, "outbox")
    findings = scan(root, policy)
    return apply_findings(findings, policy, GATE, report_only=args.report)


if __name__ == "__main__":
    sys.exit(main())
