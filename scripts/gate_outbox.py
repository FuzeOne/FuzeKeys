#!/usr/bin/env python3
"""gate-outbox — forbid direct producer calls outside the transactional-outbox relay.

A direct producer call bypasses the transactional outbox, which means events can
be published before the database transaction commits (or not at all after a crash)
— the dual-write problem. All domain event production must go through the
transactional-outbox relay declared in the policy.

The gate scans Python source files for producer patterns:
  - AIOKafkaProducer(
  - KafkaProducer(
  - producer.send(
  - producer.produce(
  - publish_event(      # unless inside the outbox relay itself

Policy: governance/outbox-policy.json

  mode: baseline-pending   Full scan; warns; suggests baseline; exits 0.
  mode: ratchet            Fails on new violations not in knownUnhandled.

  outboxPaths              List of path prefixes where outbox relay code lives
                           (direct calls are allowed there). Default: [].

Usage:
    gate_outbox.py [root]            # enforcing
    gate_outbox.py [root] --report   # report-only, always exits 0
Exit 0 = clean (or baseline-pending); 1 = violation.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib  # noqa: E402

POLICY_FILE = "outbox-policy.json"
GATE_NAME = "gate-outbox"

# Patterns that indicate a direct producer call (not inside the outbox relay)
PRODUCER_PATTERNS = re.compile(
    r"""
    AIOKafkaProducer\s*\(
    | KafkaProducer\s*\(
    | \bproducer\s*\.\s*send\s*\(
    | \bproducer\s*\.\s*produce\s*\(
    | \bpublish_event\s*\(
    """,
    re.VERBOSE,
)


def _is_in_outbox_path(rel: str, outbox_paths: list[str]) -> bool:
    for prefix in outbox_paths:
        if rel.startswith(prefix.rstrip("/") + "/") or rel == prefix:
            return True
    return False


def scan_producer_calls(root: str, outbox_paths: list[str]) -> list[str]:
    """Return a list of findings: source files with direct producer calls."""
    findings: list[str] = []
    py_files = lib.git_ls_files(root, "*.py")
    for rel in py_files:
        if _is_in_outbox_path(rel, outbox_paths):
            continue
        # skip test files — test code may legitimately mock producers
        if "/test" in rel or rel.startswith("test"):
            continue
        abs_path = os.path.join(root, rel)
        try:
            with open(abs_path, encoding="utf-8") as fh:
                content = fh.read()
        except OSError:
            continue
        if PRODUCER_PATTERNS.search(content):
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
    outbox_paths: list[str] = policy.get("outboxPaths", [])
    findings = scan_producer_calls(root, outbox_paths)

    if args.report:
        total = len(findings)
        print(f"{GATE_NAME}: {total} file(s) with direct producer call(s)")
        for f in findings:
            print(f"  direct producer call outside outbox relay: {f}")

    return lib.emit_findings(GATE_NAME, findings, policy, report_only=args.report)


if __name__ == "__main__":
    sys.exit(main())
