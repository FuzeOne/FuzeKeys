#!/usr/bin/env python3
"""gate-outbox — no direct producer call for a domain topic outside the outbox relay.

Standard: governance/data-consistency-standard.md §3.
Policy:   governance/outbox-policy.json
          (seeded: mode=baseline-pending, runtimePaths=[], knownUnhandled=[])

WHAT IS CHECKED

  O1  When data-contract.json declares non-empty emits[], scan every tracked Python
      file for direct message-broker produce patterns that bypass the transactional
      outbox.  Patterns detected:

        KafkaProducer(   AIOKafkaProducer(   producer.send(   producer.produce(
        pika.channel     aio_pika.connect    sns.publish(     sqs.send_message(
        amqp.channel     celery.send_task(

  Paths declared in policy runtimePaths are excluded — these are the outbox relay
  implementation files themselves (the ones that ARE allowed to call a broker).

  When emits[] is empty the gate passes vacuously: there are no domain topics to
  protect, so no direct-produce call can bypass the outbox for one.

Each finding has a stable key (file + line) used by the ratchet policy.  In
baseline-pending mode (the seeded default) all findings warn and exit 0; in ratchet
mode new findings fail immediately.

Usage:
  gate_outbox.py [root]           -- enforcing (exit 1 on new violations)
  gate_outbox.py [root] --report  -- report all, suggest baseline, exit 0
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_gate_lib import apply_policy, git_ls_py_files, load_policy

GATE = "outbox"

# Patterns that look like direct message-broker produce calls
_DIRECT_PRODUCE_RE = re.compile(
    r"""
    KafkaProducer\s*\(
    | AIOKafkaProducer\s*\(
    | (?<!\w)producer\s*\.\s*(?:send|produce)\s*\(
    | pika\s*\.\s*(?:BlockingConnection|channel)
    | aio_pika\s*\.\s*connect
    | (?<!\w)sns\s*\.\s*publish\s*\(
    | (?<!\w)sqs\s*\.\s*send_message\s*\(
    | amqp\s*\.\s*(?:channel|connect)
    | celery\s*\.\s*send_task\s*\(
    """,
    re.VERBOSE,
)


def _load_contract(root: str) -> Dict[str, Any]:
    path = os.path.join(root, "data-contract.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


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

    contract = _load_contract(root)
    emits = contract.get("emits", [])
    if not emits:
        # No domain topics declared; nothing to protect from a direct produce.
        return []

    runtime_paths: List[str] = policy.get("runtimePaths", []) or []
    findings: List[Tuple[str, str]] = []

    for path in git_ls_py_files(root):
        if _is_allowed(path, root, runtime_paths):
            continue
        # Skip test files — they legitimately instantiate producers for testing
        rel = os.path.relpath(path, root).replace("\\", "/")
        if re.search(r"[/\\]tests?[/\\]|test_.*\.py$", rel):
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            if _DIRECT_PRODUCE_RE.search(line):
                key = f"O1:{rel}:{lineno}"
                findings.append((
                    key,
                    f"{rel}:{lineno} — direct broker produce pattern detected outside "
                    "the outbox relay; domain events must be written to the outbox "
                    "table in the same transaction (data-consistency-standard §3). "
                    f"Add this path to runtimePaths in governance/{GATE}-policy.json "
                    "if it IS the relay implementation.",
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
