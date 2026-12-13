#!/usr/bin/env python3
"""gate-outbox — no direct producer call for a domain topic outside the outbox relay.

Data-consistency standard §3: a domain event MUST be written to the transactional
outbox table in the same transaction as the state change that produces it. Direct
calls to a Kafka/event producer from application code bypass that guarantee and
can produce events for transactions that later roll back.

This gate scans Python files for direct event-producer call patterns and flags any
that fall outside the allowed relay paths declared in the policy file.

Allowed patterns in the policy (runtimePaths): a list of file path prefixes or
exact paths whose direct-producer calls are legitimate (e.g. the outbox relay worker
itself). Files not under any declared path are flagged.

Policy file: governance/outbox-policy.json
  mode: "baseline-pending"  scan + warn + exit 0
  mode: "ratchet"           enforce; new violations outside knownUnhandled fail

Usage:
  python scripts/gate_outbox.py [root] [--report]

Exit codes: 0 = pass   1 = violation
"""
from __future__ import annotations

import os
import re
import sys
from typing import List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib  # noqa: E402

POLICY_REL = "governance/outbox-policy.json"
LABEL = "gate-outbox"

# Patterns that indicate a direct event-producer call.
# These are forbidden outside the declared outbox relay paths.
PRODUCER_PATTERNS: List[re.Pattern] = [
    re.compile(r"\bKafkaProducer\s*\("),
    re.compile(r"\bAIOKafkaProducer\s*\("),
    re.compile(r"\bproducer\.send\s*\("),
    re.compile(r"\bproducer\.send_and_wait\s*\("),
    re.compile(r"\bproducer\.produce\s*\("),
    re.compile(r"\bConfluent.*Producer\s*\("),
]


def _is_allowed(path: str, root: str, runtime_paths: List[str]) -> bool:
    """Return True if path is under one of the declared allowed runtime paths."""
    if not runtime_paths:
        return False
    rel = os.path.relpath(path, root)
    for rp in runtime_paths:
        # Normalize to forward slashes for cross-platform safety.
        norm_rel = rel.replace("\\", "/")
        norm_rp = rp.replace("\\", "/").rstrip("/")
        if norm_rel == norm_rp or norm_rel.startswith(norm_rp + "/"):
            return True
    return False


def scan_direct_producers(root: str, policy: dict) -> List[str]:
    """Return finding strings for direct producer calls outside allowed paths."""
    runtime_paths: List[str] = policy.get("runtimePaths", [])
    findings: List[str] = []
    for path in lib.tracked_py_files(root):
        if _is_allowed(path, root, runtime_paths):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            for pat in PRODUCER_PATTERNS:
                if pat.search(line):
                    rel = os.path.relpath(path, root)
                    findings.append(f"{rel}:{lineno}:direct-producer-call")
                    break
    return findings


def run(root: str = ".", report_mode: bool = False) -> int:
    policy_path = os.path.join(root, POLICY_REL)
    policy = lib.load_policy(policy_path)
    findings = scan_direct_producers(root, policy)
    return lib.report_and_exit(findings, policy, LABEL, report_mode=report_mode)


def main() -> int:
    args = sys.argv[1:]
    report_mode = "--report" in args
    args = [a for a in args if not a.startswith("--")]
    root = args[0] if args else "."
    return run(root, report_mode=report_mode)


if __name__ == "__main__":
    sys.exit(main())
