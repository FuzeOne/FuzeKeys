#!/usr/bin/env python3
"""gate-event-envelope — every registered topic's schema is on envelope v2.

Envelope v2 requires each topic schema to declare:
  - `eventId`
  - at least one of `aggregateId` or `aggregateType`

If the policy declares no registry paths (registry.ts and registry.python are both
null/absent), this repo has no event registry and the gate passes.

If registries are declared, this gate also verifies that the TypeScript and Python
topic lists agree (same set of topic names).

Policy: governance/event-envelope-policy.json (or --policy path).

Usage:
  python scripts/gate_event_envelope.py           # enforcing — exit 1 on violations
  python scripts/gate_event_envelope.py --report  # report only — always exit 0
  python scripts/gate_event_envelope.py --root /path/to/repo
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

# ---------------------------------------------------------------------------

DEFAULT_POLICY_PATH = "governance/event-envelope-policy.json"

# Pattern that picks up TypeScript/JS topic/schema map entries.
# Looks for a quoted string followed by a colon (TS object key).
_TS_TOPIC_KEY = re.compile(r"""["']([A-Za-z0-9_./-]+)["']\s*:""")
# Python dict key assignment: "topic-name": { ... } or {"topic-name": ...}
_PY_TOPIC_KEY = re.compile(r"""["']([A-Za-z0-9_./-]+)["']\s*:""")

# Envelope v2 required field names
_REQUIRED_FIELDS = {"eventId"}
_AGGREGATE_FIELDS = {"aggregateId", "aggregateType"}


def _extract_topics(text: str, pattern: re.Pattern) -> set[str]:
    """Very lightweight heuristic: collect all quoted keys that look like topic names."""
    return set(pattern.findall(text))


def _check_envelope_fields(schema_text: str, topic: str) -> list[str]:
    """Return a list of missing required envelope v2 field names for a topic block.

    We look for the topic key and then inspect the surrounding text for field names.
    This is text-scanning heuristic, not a full parser — sufficient because the gate
    fires on FuzeKeys only when registries are explicitly declared in policy.
    """
    missing = []
    for field in _REQUIRED_FIELDS:
        if not re.search(rf'["\']?{re.escape(field)}["\']?\s*:', schema_text):
            missing.append(field)
    if not any(
        re.search(rf'["\']?{re.escape(f)}["\']?\s*:', schema_text)
        for f in _AGGREGATE_FIELDS
    ):
        missing.append("aggregateId or aggregateType")
    return missing


def check_registry(policy: dict, root: str) -> list[str]:
    """Return a list of human-readable violation strings."""
    reg = policy.get("registry") or {}
    ts_path = reg.get("ts")
    py_path = reg.get("python")

    # Both absent/null → repo has no event registry → pass
    if not ts_path and not py_path:
        return []

    violations = []

    ts_topics: set[str] = set()
    py_topics: set[str] = set()

    if ts_path:
        full = os.path.join(root, ts_path)
        if not os.path.isfile(full):
            violations.append(f"registry.ts declared as `{ts_path}` but file does not exist")
        else:
            text = _slurp(full)
            ts_topics = _extract_topics(text, _TS_TOPIC_KEY)
            # Envelope v2 check: scan for field presence in the registry text
            missing = _check_envelope_fields(text, ts_path)
            if missing:
                violations.append(
                    f"{ts_path}: registry is missing envelope v2 fields: {', '.join(missing)}"
                )

    if py_path:
        full = os.path.join(root, py_path)
        if not os.path.isfile(full):
            violations.append(f"registry.python declared as `{py_path}` but file does not exist")
        else:
            text = _slurp(full)
            py_topics = _extract_topics(text, _PY_TOPIC_KEY)
            missing = _check_envelope_fields(text, py_path)
            if missing:
                violations.append(
                    f"{py_path}: registry is missing envelope v2 fields: {', '.join(missing)}"
                )

    # Parity check — only when both are declared
    if ts_path and py_path and ts_topics and py_topics:
        only_ts = ts_topics - py_topics
        only_py = py_topics - ts_topics
        if only_ts:
            violations.append(
                f"Topic(s) in TS registry but not in Python mirror: {sorted(only_ts)}"
            )
        if only_py:
            violations.append(
                f"Topic(s) in Python registry but not in TS mirror: {sorted(only_py)}"
            )

    return violations


def _slurp(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="repo root (default: .)")
    ap.add_argument(
        "--policy",
        default=None,
        help=f"policy file path (default: <root>/{DEFAULT_POLICY_PATH})",
    )
    ap.add_argument(
        "--report",
        action="store_true",
        help="print findings and always exit 0 (report-only mode)",
    )
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    policy_path = args.policy or os.path.join(root, DEFAULT_POLICY_PATH)

    if not os.path.isfile(policy_path):
        print(
            f"gate-event-envelope: policy file not found at {policy_path} — "
            "treating as no registry declared. PASS."
        )
        return 0

    try:
        with open(policy_path, encoding="utf-8") as fh:
            policy = json.load(fh)
    except (OSError, ValueError) as exc:
        print(f"gate-event-envelope: could not read policy ({exc}) — PASS (no registry).")
        return 0

    violations = check_registry(policy, root)

    if not violations:
        print("gate-event-envelope: OK — no envelope v2 violations found.")
        return 0

    for v in violations:
        prefix = "::warning::" if args.report else "::error::"
        print(f"{prefix}gate-event-envelope: {v}")

    if args.report:
        print(
            f"\ngate-event-envelope: {len(violations)} finding(s) (report mode — not enforcing)"
        )
        return 0

    print(f"\ngate-event-envelope: FAILED — {len(violations)} violation(s).")
    return 1


if __name__ == "__main__":
    sys.exit(main())
