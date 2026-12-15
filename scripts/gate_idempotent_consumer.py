#!/usr/bin/env python3
"""gate-idempotent-consumer — no raw consumer outside the shared runtime.

Standard: governance/data-consistency-standard.md §4.
Policy:   governance/idempotent-consumer-policy.json
          (seeded: mode=baseline-pending, runtimePaths=[], knownUnhandled=[])

WHAT IS CHECKED

  I1  Every tracked Python file is scanned for raw message-consumer patterns that
      bypass the shared idempotent-consumer runtime (inbox dedupe + version guard +
      DLQ).  Patterns detected:

        AIOKafkaConsumer(   KafkaConsumer(   consumer.run(   consumer.start(
        consumer.getmany(   consumer.getone(
        aiokafka.AIOKafkaConsumer(

  Paths declared in policy runtimePaths are excluded — these are the shared runtime
  files themselves (the ones that ARE the idempotent infrastructure).

Each finding has a stable key (file + line) used by the ratchet policy.  In
baseline-pending mode (the seeded default) all findings warn and exit 0; in ratchet
mode new findings fail immediately.

Usage:
  gate_idempotent_consumer.py [root]           -- enforcing (exit 1 on new violations)
  gate_idempotent_consumer.py [root] --report  -- report all, suggest baseline, exit 0
"""
from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_gate_lib import apply_policy, git_ls_py_files, load_policy

GATE = "idempotent-consumer"

# Patterns that look like raw Kafka/AMQP consumer usage
_RAW_CONSUMER_RE = re.compile(
    r"""
    AIOKafkaConsumer\s*\(
    | (?<!\w)KafkaConsumer\s*\(
    | aiokafka\s*\.\s*AIOKafkaConsumer\s*\(
    | (?<!\w)consumer\s*\.\s*(?:run|start|stop|getmany|getone)\s*\(
    """,
    re.VERBOSE,
)


def _is_allowed(path: str, root: str, runtime_paths: List[str]) -> bool:
    """Return True if path is under any of the declared runtime paths."""
    rel = os.path.relpath(path, root).replace("\\", "/")
    for rp in runtime_paths:
        rp = rp.rstrip("/")
        if rel == rp or rel.startswith(rp + "/"):
            return True
    return False


def check(root: str, policy: Dict[str, Any] | None = None) -> List[Tuple[str, str]]:
    """Scan root and return (key, description) findings."""
    if policy is None:
        policy = load_policy(root, GATE)

    runtime_paths: List[str] = policy.get("runtimePaths", []) or []
    findings: List[Tuple[str, str]] = []

    for path in git_ls_py_files(root):
        if _is_allowed(path, root, runtime_paths):
            continue
        rel = os.path.relpath(path, root).replace("\\", "/")
        # Skip test files — they legitimately instantiate consumers for testing
        if re.search(r"[/\\]tests?[/\\]|test_.*\.py$", rel):
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            if _RAW_CONSUMER_RE.search(line):
                key = f"I1:{rel}:{lineno}"
                findings.append((
                    key,
                    f"{rel}:{lineno} — raw consumer pattern detected outside the "
                    "shared idempotent-consumer runtime; consumers must be built on "
                    "the shared runtime (inbox dedupe + version guard + DLQ) per "
                    "data-consistency-standard §4. Add this path to runtimePaths in "
                    f"governance/{GATE}-policy.json if it IS the runtime implementation.",
                ))
    return findings


def main() -> int:
    args = sys.argv[1:]
    root = "."
    report_mode = False
    for a in args:
        if a == "--report":
            report_mode = True
        elif not a.startswith("-"):
            root = a

    policy = load_policy(root, GATE)
    findings = check(root, policy=policy)
    return apply_policy(policy, findings, GATE, report_mode=report_mode)


if __name__ == "__main__":
    sys.exit(main())
