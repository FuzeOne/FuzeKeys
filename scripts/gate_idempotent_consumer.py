#!/usr/bin/env python3
"""gate-idempotent-consumer — no raw Kafka consumer calls outside the shared runtime.

Scans for direct Kafka consumer instantiation outside the files listed in
`approvedRuntimePaths`. FuzeKeys uses webhook ingestion (not Kafka), so no
approved runtime paths are expected; any match is a violation.

Policy: governance/idempotent-consumer-policy.json
  mode: baseline-pending | ratchet
  approvedRuntimePaths: repo-relative paths that ARE the shared consumer runtime
  knownUnhandled: list of finding keys (shrink-only)

Patterns checked:  AIOKafkaConsumer(  KafkaConsumer(

Usage:
  python scripts/gate_idempotent_consumer.py [root] [--report]
"""
from __future__ import annotations
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib

POLICY_PATH = "governance/idempotent-consumer-policy.json"

CONSUMER_RE = re.compile(r"AIOKafkaConsumer\s*\(|KafkaConsumer\s*\(")


def check(root: str, policy: dict) -> list[str]:
    approved = set(policy.get("approvedRuntimePaths", []))
    findings = []
    for rel, lineno, _line in lib.scan_pattern(root, CONSUMER_RE):
        if rel in approved:
            continue
        findings.append(
            f"{rel}:{lineno}: raw Kafka consumer instantiation"
            " — use the shared runtime dispatch instead"
        )
    return findings


def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    root = "."
    report_only = False
    for arg in argv:
        if arg == "--report":
            report_only = True
        elif not arg.startswith("-"):
            root = arg

    policy = lib.load_policy(os.path.join(root, POLICY_PATH))
    findings = check(root, policy)
    rc = lib.apply_ratchet(findings, policy, "gate-idempotent-consumer", report_only=report_only)
    if not findings:
        print("gate-idempotent-consumer: OK")
    return rc


if __name__ == "__main__":
    sys.exit(main())
