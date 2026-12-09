#!/usr/bin/env python3
"""gate-idempotent-consumer — no raw consumer instantiation outside the runtime.

A consumer built directly on `AIOKafkaConsumer` or similar skips the shared
consumer runtime that provides idempotency (inbox dedup), version-guard ordering,
dead-letter handling, and atomic handler/inbox savepoints.  A raw consumer that
processes an event twice, or processes events out of order, is a data-integrity
hazard with no structural protection.

Checks:
  C1  No Python file outside the declared runtime paths contains a raw
      consumer instantiation: AIOKafkaConsumer, KafkaConsumer, or
      consumer.run() on a locally-constructed consumer.

The runtime paths are declared in governance/idempotent-consumer-policy.json
under "runtimePaths".  Any file in that list is exempt (it IS the runtime).

Policy: governance/idempotent-consumer-policy.json
  {
    "mode": "baseline-pending" | "ratchet" | "fail",
    "runtimePaths": ["backend/app/events/consumer.py"],
    "knownUnhandled": ["rel/path.py:C1:pattern"]
  }

Usage:
    python scripts/gate_idempotent_consumer.py [root] [--report]
"""
from __future__ import annotations

import os
import re
import sys

GATE = "idempotent-consumer-policy"

_RAW_CONSUMER_PATTERNS = [
    re.compile(r"\bAIOKafkaConsumer\s*\("),
    re.compile(r"\bKafkaConsumer\s*\("),
    # confluent_kafka consumer
    re.compile(r"\bConsumer\s*\(\s*\{"),
    # consumer.run() — a bare `.run(` on the consumer object
    re.compile(r"\bconsumer\.run\s*\("),
]

sys.path.insert(0, os.path.dirname(__file__))
from event_gate_lib import (  # noqa: E402
    apply_policy,
    read_policy,
    walk_py_files,
)


def _load_runtime_paths(root: str, policy: dict) -> set[str]:
    return {
        os.path.normpath(p)
        for p in policy.get("runtimePaths", [])
    }


def check(root: str, runtime_paths: set[str]) -> list[str]:
    findings: list[str] = []
    for _abs, rel, content in walk_py_files(root):
        norm = os.path.normpath(rel)
        if norm in runtime_paths:
            continue  # this file IS the runtime — allowed
        for pat in _RAW_CONSUMER_PATTERNS:
            if pat.search(content):
                findings.append(f"{rel}:C1:raw-consumer:{pat.pattern}")
                break  # one finding per file is enough
    return sorted(set(findings))


def main() -> int:
    args = sys.argv[1:]
    report_only = "--report" in args
    args = [a for a in args if not a.startswith("--")]
    root = args[0] if args else "."

    policy = read_policy(root, GATE)
    runtime_paths = _load_runtime_paths(root, policy)
    findings = check(root, runtime_paths)

    if not findings:
        print(
            "gate-idempotent-consumer: OK — no raw consumer instantiations found",
            flush=True,
        )
        return 0

    for f in findings:
        if report_only or policy.get("mode") == "baseline-pending":
            print(f"::warning title=gate-idempotent-consumer::{f}", flush=True)
        else:
            print(f"::error title=gate-idempotent-consumer::{f}", flush=True)

    exit_code, new, stale = apply_policy(findings, policy, report_only=report_only)

    if stale:
        for s in stale:
            print(
                f"::error title=gate-idempotent-consumer::knownUnhandled entry '{s}'"
                " is now compliant — remove it from"
                " governance/idempotent-consumer-policy.json",
                flush=True,
            )

    if exit_code == 0:
        mode = policy.get("mode", "fail")
        print(
            f"gate-idempotent-consumer: {len(findings)} finding(s)"
            f" (mode={mode} — not blocking)",
            flush=True,
        )
    else:
        print(
            f"gate-idempotent-consumer: {len(new)} new finding(s) — FAIL",
            flush=True,
        )

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
