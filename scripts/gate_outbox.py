#!/usr/bin/env python3
"""gate-outbox — no direct Kafka producer calls outside the outbox relay.

Scans Python source files for direct producer patterns and fails when found
outside the runtime package paths declared in the policy.

Policy: governance/outbox-policy.json
  mode: "baseline-pending" | "ratchet"
  knownUnhandled: ["backend/app/events.py:12"]
  runtimePaths: ["backend/app/messaging/"]  # paths allowed to use producers directly
"""
from __future__ import annotations
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
import event_gate_lib as lib

GATE_NAME = "gate-outbox"

# Direct Kafka producer patterns
PRODUCER_PATTERNS = [
    re.compile(r'\bAIOKafkaProducer\s*\('),
    re.compile(r'\bKafkaProducer\s*\('),
    re.compile(r'\bProducerRecord\s*\('),
    re.compile(r'\.send_and_wait\s*\('),
    re.compile(r'(?:^|[\s(,])producer\.send\s*\(', re.M),
    re.compile(r'(?:^|[\s(,])producer\.produce\s*\(', re.M),
    re.compile(r'\baiokafka\b.*[Pp]roducer'),
    re.compile(r'from\s+aiokafka\s+import\s+[^#\n]*\bAIOKafkaProducer\b'),
    re.compile(r'from\s+kafka\s+import\s+[^#\n]*\bKafkaProducer\b'),
    re.compile(r'from\s+confluent_kafka\s+import\s+[^#\n]*\bProducer\b'),
]


def find_violations(root: str, policy: dict) -> list[str]:
    """Return list of 'relpath:lineno' entries where direct producer calls occur."""
    runtime_paths = policy.get("runtimePaths", []) or []
    violations = []

    for path in lib.python_source_files(root):
        rel = os.path.relpath(path, root).replace("\\", "/")
        # Skip runtime paths (they are permitted to use producers directly)
        if any(rel.startswith(rp.rstrip("/")) for rp in runtime_paths):
            continue
        # Skip test files
        if re.search(r"(?:^|/)(?:tests?|__tests?__)/", rel):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                for lineno, line in enumerate(f, 1):
                    stripped = line.strip()
                    if stripped.startswith("#"):
                        continue
                    for pat in PRODUCER_PATTERNS:
                        if pat.search(line):
                            violations.append(f"{rel}:{lineno}")
                            break
        except OSError:
            pass
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description=GATE_NAME)
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()

    root = args.root
    policy = lib.load_policy(root, "outbox")
    findings = find_violations(root, policy)

    if args.report:
        if findings:
            print(f"{GATE_NAME} report: {len(findings)} direct producer call(s):")
            for f in findings:
                print(f"  {f}")
            print("\nSuggested knownUnhandled entries:")
            for f in findings:
                print(f'  "{f}"')
        else:
            print(f"{GATE_NAME} report: no direct producer calls found (clean)")
        return 0

    return lib.apply_ratchet(findings, policy, GATE_NAME)


if __name__ == "__main__":
    sys.exit(main())
