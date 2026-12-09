#!/usr/bin/env python3
"""gate-idempotent-consumer — every consumer uses the shared runtime.

Scans Python source files for raw Kafka consumer patterns that bypass
the shared idempotent-consumer runtime (inbox dedupe, version guard, DLQ).

Policy: governance/idempotent-consumer-policy.json
  mode: "baseline-pending" | "ratchet"
  knownUnhandled: ["backend/app/consumers/raw.py:5"]
  runtimePaths: ["backend/app/messaging/"]  # runtime package paths (exempt)
"""
from __future__ import annotations
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
import event_gate_lib as lib

GATE_NAME = "gate-idempotent-consumer"

# Raw consumer patterns that bypass the shared runtime
CONSUMER_PATTERNS = [
    re.compile(r'\bAIOKafkaConsumer\s*\('),
    re.compile(r'\bKafkaConsumer\s*\('),
    re.compile(r'(?:^|[\s(,])consumer\.run\s*\(', re.M),
    re.compile(r'(?:^|[\s(,])consumer\.getmany\s*\(', re.M),
    re.compile(r'(?:^|[\s(,])consumer\.getone\s*\(', re.M),
    re.compile(r'(?:^|[\s(,])consumer\.subscribe\s*\(', re.M),
    re.compile(r'from\s+aiokafka\s+import\s+[^#\n]*\bAIOKafkaConsumer\b'),
    re.compile(r'from\s+kafka\s+import\s+[^#\n]*\bKafkaConsumer\b'),
    re.compile(r'\bkafka\.consumer\s*\('),
    re.compile(r'\bconfluent_kafka\b.*[Cc]onsumer\s*\('),
]


def find_violations(root: str, policy: dict) -> list[str]:
    """Return list of 'relpath:lineno' entries where raw consumer calls occur."""
    runtime_paths = policy.get("runtimePaths", []) or []
    violations = []

    for path in lib.python_source_files(root):
        rel = os.path.relpath(path, root).replace("\\", "/")
        # Skip runtime package paths (they define the shared consumer)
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
                    for pat in CONSUMER_PATTERNS:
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
    policy = lib.load_policy(root, "idempotent-consumer")
    findings = find_violations(root, policy)

    if args.report:
        if findings:
            print(f"{GATE_NAME} report: {len(findings)} raw consumer call(s):")
            for f in findings:
                print(f"  {f}")
            print("\nSuggested knownUnhandled entries:")
            for f in findings:
                print(f'  "{f}"')
        else:
            print(f"{GATE_NAME} report: no raw consumer calls found (clean)")
        return 0

    return lib.apply_ratchet(findings, policy, GATE_NAME)


if __name__ == "__main__":
    sys.exit(main())
