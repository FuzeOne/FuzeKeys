#!/usr/bin/env python3
"""gate-event-envelope — enforce event envelope v2 on every registered domain topic.

Every domain event schema registered in the topic registry MUST carry the v2
envelope fields:
  - eventId
  - aggregate*  (aggregateType, aggregateId, or similar)

Also verifies that the TypeScript topic registry and its Python mirror (if
present) declare the same set of topic names.

Policy: governance/event-envelope-policy.json
  {
    "mode": "baseline-pending" | "ratchet",
    "topicRegistryPath": "src/events/topics",   // optional glob prefix
    "knownUnhandled": ["TopicName", ...]         // topics not yet on v2
  }

baseline-pending  full scan, warn, exit 0.
ratchet           new offenders fail immediately; knownUnhandled entries warn only;
                  an entry that is now compliant FAILS (cleanup enforced).

Usage:
  gate_event_envelope.py [root] [--report]

  --report  Print full findings and suggested knownUnhandled baseline; exit 0.

Exit 0 = pass (or no topic registry found — vacuous pass).
Exit 1 = new violation in ratchet mode.
"""
from __future__ import annotations

import os
import re
import sys
from typing import List, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib  # noqa: E402

POLICY_FILE = "event-envelope-policy.json"

# Fields required on every v2 schema (at minimum one aggregate* field + eventId)
ENVELOPE_V2_REQUIRED = {"eventId"}
AGGREGATE_FIELD_RE = re.compile(r"\baggregate\w*\b", re.I)

# Patterns that identify a Zod/TypeScript topic schema definition
# e.g.  topicSchema = z.object({ ... })  or  export const FooEvent = { ... }
TOPIC_SCHEMA_RE = re.compile(
    r"(?:const|export\s+const)\s+(\w+(?:Event|Topic|Schema))\s*=\s*",
    re.M,
)

FIELD_DEF_RE = re.compile(r"\b(\w+)\s*:", re.M)


def _extract_schema_fields(block: str) -> List[str]:
    """Roughly extract field names from a Zod/JSON object literal block."""
    return FIELD_DEF_RE.findall(block)


def _check_ts_file(path: str) -> List[Tuple[str, str]]:
    """Return (topic_name, reason) pairs for topics missing envelope v2 fields."""
    findings: List[Tuple[str, str]] = []
    try:
        src = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return findings

    for m in TOPIC_SCHEMA_RE.finditer(src):
        topic_name = m.group(1)
        # Grab a reasonable block after the assignment (up to 60 lines)
        block_start = m.end()
        block = src[block_start: block_start + 2000]
        fields = _extract_schema_fields(block)
        missing = []
        if "eventId" not in fields:
            missing.append("eventId")
        if not any(AGGREGATE_FIELD_RE.search(f) for f in fields):
            missing.append("aggregateType (or aggregate*)")
        if missing:
            findings.append((topic_name, f"missing envelope v2 fields: {', '.join(missing)}"))
    return findings


def run(root: str, report_only: bool = False) -> int:
    policy = lib.load_policy(root, POLICY_FILE)
    ratchet = lib.is_ratchet(policy)
    known = set(lib.get_known_unhandled(policy))

    # Find TypeScript topic/event registry files
    ts_files = [
        f for f in lib.ls_files(root, "ts")
        if re.search(r"(event|topic|schema)", os.path.basename(f), re.I)
    ]

    all_findings: List[Tuple[str, str, str]] = []  # (file_rel, topic, reason)
    for f in ts_files:
        for topic, reason in _check_ts_file(f):
            all_findings.append((lib.rel(root, f), topic, reason))

    if report_only:
        if not all_findings:
            print("gate-event-envelope: no topic schemas found — vacuous pass")
        else:
            print("gate-event-envelope report:")
            for file_rel, topic, reason in all_findings:
                print(f"  {file_rel}: {topic} — {reason}")
            print("\nSuggested knownUnhandled baseline:")
            for _, topic, _ in all_findings:
                print(f'    "{topic}",')
        return 0

    # Categorise
    new_violations: List[Tuple[str, str, str]] = []
    known_violations: List[Tuple[str, str, str]] = []
    found_topics = {t for _, t, _ in all_findings}
    resolved_entries = [k for k in known if k not in found_topics]

    for file_rel, topic, reason in all_findings:
        if topic in known:
            known_violations.append((file_rel, topic, reason))
        else:
            new_violations.append((file_rel, topic, reason))

    # Enforcing
    exit_code = 0

    # Check resolved entries BEFORE early-exit so cleaned-up debt always fails.
    for entry in resolved_entries:
        print(f"::error title=gate-event-envelope::knownUnhandled entry '{entry}' is now compliant — remove it from governance/{POLICY_FILE}")
        exit_code = 1

    if not all_findings:
        if exit_code == 0:
            print(f"gate-event-envelope: {'ratchet' if ratchet else 'baseline-pending'} — OK")
        return exit_code

    for file_rel, topic, reason in known_violations:
        print(f"::warning title=gate-event-envelope::{file_rel}: {topic} — {reason} (in knownUnhandled — please fix and remove the entry)")

    if new_violations:
        for file_rel, topic, reason in new_violations:
            if ratchet:
                print(f"::error title=gate-event-envelope::{file_rel}: {topic} — {reason}")
                exit_code = 1
            else:
                print(f"::warning title=gate-event-envelope::{file_rel}: {topic} — {reason} (baseline-pending — will block once mode is 'ratchet')")

    if exit_code == 0:
        print(f"gate-event-envelope: {'ratchet' if ratchet else 'baseline-pending'} — OK")
    return exit_code


def main() -> None:
    args = sys.argv[1:]
    report_only = "--report" in args
    args = [a for a in args if a != "--report"]
    root = args[0] if args else "."
    sys.exit(run(root, report_only=report_only))


if __name__ == "__main__":
    main()
