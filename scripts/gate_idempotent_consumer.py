#!/usr/bin/env python3
"""gate-idempotent-consumer — enforce the shared consumer runtime standard.

Every event consumer must be built on the shared runtime. Direct instantiation
of raw Kafka consumer objects outside the runtime package bypasses the
idempotency and dead-letter machinery, leaving the service vulnerable to
double-processing and silent data loss on consumer failure.

The gate scans Python source files for raw consumer patterns:
  - AIOKafkaConsumer(
  - KafkaConsumer(
  - consumer.run(
  - consumer.start(
  - aiokafka.AIOKafkaConsumer

...and reports any occurrence OUTSIDE the paths declared as the runtime in
the policy's `runtimePaths` list.

Policy: governance/idempotent-consumer-policy.json

  mode: baseline-pending   Full scan; warns; suggests baseline; exits 0.
  mode: ratchet            Fails on new violations not in knownUnhandled.

  runtimePaths             List of path prefixes that constitute the shared
                           runtime (raw consumer patterns are allowed there).
                           Default: [].

Usage:
    gate_idempotent_consumer.py [root]            # enforcing
    gate_idempotent_consumer.py [root] --report   # report-only, always exits 0
Exit 0 = clean (or baseline-pending); 1 = violation.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib  # noqa: E402

POLICY_FILE = "idempotent-consumer-policy.json"
GATE_NAME = "gate-idempotent-consumer"

# Patterns that indicate raw consumer usage (must only appear inside runtimePaths)
RAW_CONSUMER_PATTERNS = re.compile(
    r"""
    AIOKafkaConsumer\s*\(
    | KafkaConsumer\s*\(
    | aiokafka\s*\.\s*AIOKafkaConsumer
    | \bconsumer\s*\.\s*run\s*\(
    | \bconsumer\s*\.\s*start\s*\(\s*\)
    """,
    re.VERBOSE,
)


def _is_in_runtime_path(rel: str, runtime_paths: list[str]) -> bool:
    for prefix in runtime_paths:
        if rel.startswith(prefix.rstrip("/") + "/") or rel == prefix:
            return True
    return False


def scan_raw_consumers(root: str, runtime_paths: list[str]) -> list[str]:
    """Return a list of findings: files using raw consumer patterns outside the runtime."""
    findings: list[str] = []
    py_files = lib.git_ls_files(root, "*.py")
    for rel in py_files:
        if _is_in_runtime_path(rel, runtime_paths):
            continue
        # skip test files — tests may mock consumer objects
        if "/test" in rel or rel.startswith("test"):
            continue
        abs_path = os.path.join(root, rel)
        try:
            with open(abs_path, encoding="utf-8") as fh:
                content = fh.read()
        except OSError:
            continue
        if RAW_CONSUMER_PATTERNS.search(content):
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
    runtime_paths: list[str] = policy.get("runtimePaths", [])
    findings = scan_raw_consumers(root, runtime_paths)

    if args.report:
        total = len(findings)
        print(f"{GATE_NAME}: {total} file(s) with raw consumer instantiation outside the runtime")
        for f in findings:
            print(f"  raw consumer outside runtime: {f}")

    return lib.emit_findings(GATE_NAME, findings, policy, report_only=args.report)


if __name__ == "__main__":
    sys.exit(main())
