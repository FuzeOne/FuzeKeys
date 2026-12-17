#!/usr/bin/env python3
"""gate-idempotent-consumer — no raw Kafka consumer instantiations outside declared runtime.

Standard: governance/data-consistency-standard.md §4.
Policy:   governance/idempotent-consumer-policy.json

Files whose repo-relative path starts with one of ``policy.runtimePaths`` are
allowed to instantiate consumers.  Everything else is a violation.

Modes
-----
baseline-pending  Scan everything; emit ``::warning``; exit 0 always.
ratchet           Exit 1 for violations not in ``knownUnhandled``.

``--report`` flag overrides: always exit 0.

Usage
-----
    python scripts/gate_idempotent_consumer.py [--report] [root]
"""

import argparse
import os
import re
import sys
from typing import List, Tuple

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from event_gate_lib import (  # noqa: E402
    git_tracked_files,
    is_enforcing,
    load_policy,
    rel,
)

GATE_NAME = "gate-idempotent-consumer"
POLICY_REL = "governance/idempotent-consumer-policy.json"

DEFAULT_POLICY = {
    "mode": "ratchet",
    "runtimePaths": [],
    "knownUnhandled": [],
}

_VIOLATION_PATTERNS = [
    re.compile(r"AIOKafkaConsumer\s*\("),
    re.compile(r"KafkaConsumer\s*\("),
    re.compile(r"from\s+aiokafka[.\s].*import.*Consumer"),
    re.compile(r"from\s+kafka[.\s].*import.*Consumer"),
]


def _scan_file(path: str) -> List[Tuple[str, int, str]]:
    """Return ``(path, line_no, matched_text)`` for each consumer hit."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return []

    hits: List[Tuple[str, int, str]] = []
    for i, line in enumerate(lines, start=1):
        for pat in _VIOLATION_PATTERNS:
            m = pat.search(line)
            if m:
                hits.append((path, i, m.group(0).strip()))
                break
    return hits


def _is_runtime(file_rel: str, runtime_paths: List[str]) -> bool:
    return any(file_rel.startswith(rp) for rp in runtime_paths)


def run(root: str, report_only: bool) -> int:
    policy_path = os.path.join(root, POLICY_REL)
    policy, _policy_source = load_policy(policy_path, DEFAULT_POLICY)

    enforcing = is_enforcing(policy) and not report_only
    runtime_paths: List[str] = policy.get("runtimePaths", [])
    known: List[str] = policy.get("knownUnhandled", [])

    findings: List[Tuple[str, int, str]] = []
    for abs_path in git_tracked_files(root, ".py"):
        file_rel = rel(abs_path, root)
        if _is_runtime(file_rel, runtime_paths):
            continue
        findings.extend(_scan_file(abs_path))

    if not findings:
        print(f"{GATE_NAME}: OK")
        return 0

    new_violations: List[Tuple[str, int, str]] = []
    for path, line_no, matched in findings:
        file_rel = rel(path, root)
        key = f"{file_rel}:{line_no}"
        message = (
            f"{file_rel}:{line_no} raw consumer instantiation ({matched!r}) outside "
            f"declared runtime — add path prefix to runtimePaths in policy"
        )
        if key in known:
            print(f"::warning title={GATE_NAME}::{message} [known-unhandled]")
        else:
            new_violations.append((path, line_no, matched))
            if enforcing:
                print(f"::error title={GATE_NAME}::{message}")
            else:
                print(f"::warning title={GATE_NAME}::{message}")

    total = len(findings)
    new_count = len(new_violations)
    print(f"{GATE_NAME}: {total} finding(s) ({new_count} new)")

    if enforcing and new_violations:
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--report",
        action="store_true",
        help="Informational scan: always exit 0.",
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=".",
        help="Repository root (default: current directory).",
    )
    args = parser.parse_args()
    sys.exit(run(os.path.abspath(args.root), report_only=args.report))


if __name__ == "__main__":
    main()
