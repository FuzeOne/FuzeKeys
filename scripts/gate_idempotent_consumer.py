#!/usr/bin/env python3
"""gate-idempotent-consumer — no raw Kafka consumer usage outside the runtime package.

Scans Python and TypeScript source files for raw Kafka consumer instantiation or
start calls that bypass the shared idempotent-consumer runtime
(data-consistency-standard.md §4).

Prohibited patterns (outside runtimePaths):
  AIOKafkaConsumer(
  consumer.run(
  kafka.consumer(

Policy: governance/idempotent-consumer-policy.json
  {
    "mode": "baseline-pending" | "ratchet",
    "runtimePaths": ["backend/app/events/runtime.py"],  // exempt (the runtime itself)
    "knownUnhandled": ["backend/app/x.py:17"]
  }

baseline-pending  full scan, warn, exit 0.
ratchet           new offenders fail; knownUnhandled entries warn; resolved entries fail.

Usage:
  gate_idempotent_consumer.py [root] [--report]

Exit 0 = pass / no violations.  Exit 1 = new violation in ratchet mode.
"""
from __future__ import annotations

import os
import re
import sys
from typing import List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib  # noqa: E402

POLICY_FILE = "idempotent-consumer-policy.json"

PROHIBITED: List[re.Pattern] = [
    re.compile(r"\bAIOKafkaConsumer\s*\("),
    re.compile(r"\bconsumer\.run\s*\("),
    re.compile(r"\bkafka\.consumer\s*\("),
    re.compile(r"\bKafkaConsumer\s*\("),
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

    source_files = [
        f for f in lib.ls_files(root, "py", "ts")
        if not _is_exempt(f, runtime_paths)
    ]

    all_findings: List[Tuple[str, int, str]] = []
    for f in source_files:
        for lineno, text in _scan_file(f):
            all_findings.append((lib.rel(root, f), lineno, text))

    if report_only:
        if not all_findings:
            print("gate-idempotent-consumer: no raw consumer usage found — vacuous pass")
        else:
            print("gate-idempotent-consumer report (raw consumer usage outside runtime):")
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
            print(f"::error title=gate-idempotent-consumer::knownUnhandled entry '{entry}' is now compliant — remove it from governance/{POLICY_FILE}")
            exit_code = 1

    if not all_findings:
        if exit_code == 0:
            print(f"gate-idempotent-consumer: {'ratchet' if ratchet else 'baseline-pending'} — OK")
        return exit_code

    for file_rel, lineno, text in all_findings:
        key = f"{file_rel}:{lineno}"
        if key in known:
            print(f"::warning title=gate-idempotent-consumer::{file_rel}:{lineno} — raw consumer usage (in knownUnhandled — please fix)")
        elif ratchet:
            print(f"::error title=gate-idempotent-consumer::{file_rel}:{lineno} — raw consumer usage outside runtime: {text.strip()}")
            exit_code = 1
        else:
            print(f"::warning title=gate-idempotent-consumer::{file_rel}:{lineno} — raw consumer usage outside runtime (baseline-pending)")

    return exit_code


def main() -> None:
    args = sys.argv[1:]
    report_only = "--report" in args
    args = [a for a in args if a != "--report"]
    root = args[0] if args else "."
    sys.exit(run(root, report_only=report_only))


if __name__ == "__main__":
    main()
