#!/usr/bin/env python3
"""gate-outbox — no direct producer calls outside the transactional-outbox relay.

Checks that no Python file uses a Kafka or AMQP producer API directly, unless
that file is listed in the policy's ``relayPaths`` (the outbox relay
implementation is ALLOWED to call produce() — that is its job).

Detected patterns
-----------------
  KafkaProducer(
  AIOKafkaProducer(
  producer.send(
  producer.produce(
  pika.BlockingConnection(
  aio_pika.connect(

Policy: governance/outbox-policy.json
  relayPaths: list of path prefixes (relative to repo root) that are exempt
              because they ARE the relay implementation.

Usage:  gate_outbox.py [root] [--report]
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

POLICY_NAME = "outbox"

# ---------------------------------------------------------------------------
# Patterns that signal a direct producer call
# ---------------------------------------------------------------------------

_PRODUCER_PATTERNS: List[re.Pattern] = [
    re.compile(r"\bKafkaProducer\s*\("),
    re.compile(r"\bAIOKafkaProducer\s*\("),
    re.compile(r"\bproducer\.send\s*\("),
    re.compile(r"\bproducer\.produce\s*\("),
    re.compile(r"\bpika\.BlockingConnection\s*\("),
    re.compile(r"\baio_pika\.connect\s*\("),
]


# ---------------------------------------------------------------------------
# Scan
# ---------------------------------------------------------------------------

def scan(root: str) -> List[str]:
    """Return findings: files with direct producer calls outside relay paths."""
    policy = load_policy(root, POLICY_NAME)
    relay_paths: List[str] = policy.get("relayPaths", [])

    all_py = git_ls_files(root, ["*.py", "**/*.py"])
    findings: List[str] = []

    for abs_path in all_py:
        rel = os.path.relpath(abs_path, root).replace("\\", "/")

        # Skip files that are part of the relay implementation
        if any(rel.startswith(rp.rstrip("/")) for rp in relay_paths):
            continue

        try:
            with open(abs_path, "r", encoding="utf-8", errors="ignore") as fh:
                source = fh.read()
        except OSError:
            continue

        for lineno, line in enumerate(source.splitlines(), 1):
            for pat in _PRODUCER_PATTERNS:
                if pat.search(line):
                    findings.append(
                        f"{rel}:{lineno} — direct producer call: {line.strip()}"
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
