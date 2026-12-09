#!/usr/bin/env python3
"""gate-outbox — no direct producer calls for domain topics outside the outbox relay.

A service that calls a Kafka/AMQP producer directly for a domain topic (instead of
writing to the transactional outbox table first) can produce a half-committed event:
the state change and the event publish are not atomic, so a crash between them leaves
consumers seeing an event whose state never landed, or missing an event whose state did.

Checks:
  O1  No Python file outside the declared relay paths contains a direct producer
      call for a domain topic (AIOKafkaProducer, confluent_kafka.Producer,
      or a .produce() / .send() pattern on a topic variable).

The relay paths are declared in governance/outbox-policy.json under "relayPaths".
Any file listed there is exempt from O1 (it IS the relay).

Policy: governance/outbox-policy.json
  {
    "mode": "baseline-pending" | "ratchet" | "fail",
    "relayPaths": ["backend/app/events/relay.py"],
    "knownUnhandled": ["rel/path.py:O1:pattern"]
  }

Usage:
    python scripts/gate_outbox.py [root] [--report]
"""
from __future__ import annotations

import os
import re
import sys

GATE = "outbox-policy"

# Patterns that indicate a direct producer call.
# We look for explicit producer class instantiation and .produce()/.send() with
# a topic argument that looks like a domain-event topic (contains a dot or slash).
_PRODUCER_PATTERNS = [
    re.compile(r"\bAIOKafkaProducer\s*\("),
    re.compile(r"\bconfluentkafka\.Producer\s*\("),
    re.compile(r"\bconfluentkafka\.SerializingProducer\s*\("),
    re.compile(r'(?:^|[^#])\s*\w+\s*=\s*Producer\s*\(\s*["\']?bootstrap', re.MULTILINE),
]
# .produce("topic.name", ...) — a topic argument containing a dot is likely a domain topic
_PRODUCE_CALL_RE = re.compile(
    r'\.produce\s*\(\s*["\']([^"\']+\.[^"\']+)["\']',
)
_SEND_CALL_RE = re.compile(
    r'\.send\s*\(\s*["\']([^"\']+\.[^"\']+)["\']',
)

sys.path.insert(0, os.path.dirname(__file__))
from event_gate_lib import (  # noqa: E402
    apply_policy,
    read_policy,
    walk_py_files,
)


def _load_relay_paths(root: str, policy: dict) -> set[str]:
    return {
        os.path.normpath(p)
        for p in policy.get("relayPaths", [])
    }


def check(root: str, relay_paths: set[str]) -> list[str]:
    findings: list[str] = []
    for _abs, rel, content in walk_py_files(root):
        norm = os.path.normpath(rel)
        if norm in relay_paths:
            continue  # this file IS the relay — allowed
        for pat in _PRODUCER_PATTERNS:
            if pat.search(content):
                findings.append(f"{rel}:O1:direct-producer-instantiation")
                break
        else:
            for pat, label in [
                (_PRODUCE_CALL_RE, "O1:direct-.produce()-call"),
                (_SEND_CALL_RE, "O1:direct-.send()-call"),
            ]:
                for m in pat.finditer(content):
                    findings.append(f"{rel}:{label}:{m.group(1)!r}")
    return sorted(set(findings))


def main() -> int:
    args = sys.argv[1:]
    report_only = "--report" in args
    args = [a for a in args if not a.startswith("--")]
    root = args[0] if args else "."

    policy = read_policy(root, GATE)
    relay_paths = _load_relay_paths(root, policy)
    findings = check(root, relay_paths)

    if not findings:
        print("gate-outbox: OK — no direct producer calls found", flush=True)
        return 0

    for f in findings:
        if report_only or policy.get("mode") == "baseline-pending":
            print(f"::warning title=gate-outbox::{f}", flush=True)
        else:
            print(f"::error title=gate-outbox::{f}", flush=True)

    exit_code, new, stale = apply_policy(findings, policy, report_only=report_only)

    if stale:
        for s in stale:
            print(
                f"::error title=gate-outbox::knownUnhandled entry '{s}'"
                " is now compliant — remove it from governance/outbox-policy.json",
                flush=True,
            )

    if exit_code == 0:
        mode = policy.get("mode", "fail")
        print(
            f"gate-outbox: {len(findings)} finding(s)"
            f" (mode={mode} — not blocking)",
            flush=True,
        )
    else:
        print(
            f"gate-outbox: {len(new)} new finding(s) — FAIL",
            flush=True,
        )

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
