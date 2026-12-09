#!/usr/bin/env python3
"""gate-outbox — no direct producer calls outside the transactional-outbox relay.

Any direct Kafka/event producer instantiation outside the files listed in
`approvedRelayPaths` is a violation. If `emits` in data-contract.json is empty
no approved relay paths are expected, and ANY producer instantiation fails.

Policy: governance/outbox-policy.json
  mode: baseline-pending | ratchet
  approvedRelayPaths: repo-relative paths allowed to hold producer code
  knownUnhandled: list of finding keys (shrink-only)

Patterns checked:  AIOKafkaProducer(  KafkaProducer(

Usage:
  python scripts/gate_outbox.py [root] [--report]
"""
from __future__ import annotations
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib

POLICY_PATH = "governance/outbox-policy.json"

PRODUCER_RE = re.compile(r"AIOKafkaProducer\s*\(|KafkaProducer\s*\(")


def check(root: str, policy: dict) -> list[str]:
    approved = set(policy.get("approvedRelayPaths", []))
    findings = []
    for rel, lineno, _line in lib.scan_pattern(root, PRODUCER_RE):
        if rel in approved:
            continue
        findings.append(
            f"{rel}:{lineno}: direct Kafka producer instantiation"
            " — route through the outbox table instead"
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
    rc = lib.apply_ratchet(findings, policy, "gate-outbox", report_only=report_only)
    if not findings:
        print("gate-outbox: OK")
    return rc


if __name__ == "__main__":
    sys.exit(main())
