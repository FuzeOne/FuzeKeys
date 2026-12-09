#!/usr/bin/env python3
"""gate-outbox — no direct domain-event producer calls outside the outbox relay.

Scans Python source files for direct Kafka producer calls that bypass the
transactional-outbox relay (data-consistency-standard.md §3).

Prohibited patterns (outside runtimePaths):
  KafkaProducer(
  AIOKafkaProducer(
  .producer.send(
  .produce(          # aiokafka / confluent producer method
  producer.produce(

Policy: governance/outbox-policy.json
  {
    "mode": "baseline-pending" | "ratchet",
    "runtimePaths": ["backend/app/events/relay.py"],  // exempt (the outbox itself)
    "knownUnhandled": ["backend/app/x.py:42"]
  }

baseline-pending  full scan, warn, exit 0.
ratchet           new offenders fail; knownUnhandled entries warn; resolved entries fail.

Usage:
  gate_outbox.py [root] [--report]

Exit 0 = pass / no violations.  Exit 1 = new violation in ratchet mode.
"""
from __future__ import annotations

import os
import re
import sys
from typing import List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib  # noqa: E402

POLICY_FILE = "outbox-policy.json"

PROHIBITED: List[re.Pattern] = [
    re.compile(r"\bKafkaProducer\s*\("),
    re.compile(r"\bAIOKafkaProducer\s*\("),
    re.compile(r"\.producer\.send\s*\("),
    re.compile(r"\bproducer\.produce\s*\("),
    re.compile(r"\bproducer\.send\s*\("),
]


def _scan_file(path: str) -> List[Tuple[int, str]]:
    """Return (line_number, matched_text) pairs for prohibited patterns."""
    findings: List[Tuple[int, str]] = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for lineno, line in enumerate(f, 1):
                for pat in PROHIBITED:
                    if pat.search(line):
                        findings.append((lineno, line.rstrip()))
                        break
    except OSError:
        pass
    return findings


def _is_exempt(path: str, runtime_paths: List[str]) -> bool:
    norm = os.path.normpath(path)
    return any(norm.startswith(r) for r in runtime_paths)


def run(root: str, report_only: bool = False) -> int:
    policy = lib.load_policy(root, POLICY_FILE)
    ratchet = lib.is_ratchet(policy)
    known = set(lib.get_known_unhandled(policy))
    runtime_paths = lib.get_runtime_paths(policy, root)

    py_files = [
        f for f in lib.ls_files(root, "py")
        if not _is_exempt(f, runtime_paths)
    ]

    all_findings: List[Tuple[str, int, str]] = []
    for f in py_files:
        for lineno, text in _scan_file(f):
            all_findings.append((lib.rel(root, f), lineno, text))

    if report_only:
        if not all_findings:
            print("gate-outbox: no direct producer calls found — vacuous pass")
        else:
            print("gate-outbox report (direct producer calls outside outbox relay):")
            for file_rel, lineno, text in all_findings:
                print(f"  {file_rel}:{lineno}  {text.strip()}")
            print("\nSuggested knownUnhandled baseline:")
            for file_rel, lineno, _ in all_findings:
                print(f'    "{file_rel}:{lineno}",')
        return 0

    exit_code = 0
    found_keys = {f"{fr}:{ln}" for fr, ln, _ in all_findings}

    # Check for resolved entries BEFORE the early-exit so a cleaned-up debt entry
    # always fails (encourages shrinking the list).
    for entry in known:
        if entry not in found_keys:
            print(f"::error title=gate-outbox::knownUnhandled entry '{entry}' is now compliant — remove it from governance/{POLICY_FILE}")
            exit_code = 1

    if not all_findings:
        if exit_code == 0:
            print(f"gate-outbox: {'ratchet' if ratchet else 'baseline-pending'} — OK")
        return exit_code

    for file_rel, lineno, text in all_findings:
        key = f"{file_rel}:{lineno}"
        if key in known:
            print(f"::warning title=gate-outbox::{file_rel}:{lineno} — direct producer call (in knownUnhandled — please fix)")
        elif ratchet:
            print(f"::error title=gate-outbox::{file_rel}:{lineno} — direct producer call outside outbox relay: {text.strip()}")
            exit_code = 1
        else:
            print(f"::warning title=gate-outbox::{file_rel}:{lineno} — direct producer call outside outbox relay (baseline-pending)")

    return exit_code


def main() -> None:
    args = sys.argv[1:]
    report_only = "--report" in args
    args = [a for a in args if a != "--report"]
    root = args[0] if args else "."
    sys.exit(run(root, report_only=report_only))


if __name__ == "__main__":
    main()
