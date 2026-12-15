#!/usr/bin/env python3
"""gate-idempotent-consumer — no raw consumer calls outside the shared runtime.

Checks that no Python file uses a raw Kafka consumer API directly, unless that
file is listed in the policy's ``runtimePaths`` (the consumer runtime
implementation is ALLOWED to use the raw API — that is its job).

Detected patterns
-----------------
  AIOKafkaConsumer(
  KafkaConsumer(
  consumer.run(
  kafka.consumer(

Policy: governance/idempotent-consumer-policy.json
  runtimePaths: list of path prefixes (relative to repo root) that are exempt
                because they ARE the consumer runtime.

Usage:  gate_idempotent_consumer.py [root] [--report]
Exit 0 = pass / vacuous / baseline-pending; exit 1 = ratchet violation.
"""
from __future__ import annotations

import os
import re
import sys
from typing import List

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from event_gate_lib import git_ls_files, load_policy, run_gate  # noqa: E402

POLICY_NAME = "idempotent-consumer"

# ---------------------------------------------------------------------------
# Patterns that signal a raw consumer call
# ---------------------------------------------------------------------------

_CONSUMER_PATTERNS: List[re.Pattern] = [
    re.compile(r"\bAIOKafkaConsumer\s*\("),
    re.compile(r"\bKafkaConsumer\s*\("),
    re.compile(r"\bconsumer\.run\s*\("),
    re.compile(r"\bkafka\.consumer\s*\("),
]


# ---------------------------------------------------------------------------
# Scan
# ---------------------------------------------------------------------------

def scan(root: str) -> List[str]:
    """Return findings: files with raw consumer calls outside runtime paths."""
    policy = load_policy(root, POLICY_NAME)
    runtime_paths: List[str] = policy.get("runtimePaths", [])

    all_py = git_ls_files(root, ["*.py", "**/*.py"])
    findings: List[str] = []

    for abs_path in all_py:
        rel = os.path.relpath(abs_path, root).replace("\\", "/")

        # Skip files that are part of the consumer runtime
        if any(rel.startswith(rp.rstrip("/")) for rp in runtime_paths):
            continue

        try:
            with open(abs_path, "r", encoding="utf-8", errors="ignore") as fh:
                source = fh.read()
        except OSError:
            continue

        for lineno, line in enumerate(source.splitlines(), 1):
            for pat in _CONSUMER_PATTERNS:
                if pat.search(line):
                    findings.append(
                        f"{rel}:{lineno} — raw consumer call: {line.strip()}"
                    )
                    break  # one finding per line is enough

    return findings


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    args = sys.argv[1:]
    report_mode = "--report" in args
    args = [a for a in args if a != "--report"]
    root = os.path.abspath(args[0]) if args else os.path.abspath(".")
    run_gate(root, POLICY_NAME, scan, report_mode=report_mode)


if __name__ == "__main__":
    main()
