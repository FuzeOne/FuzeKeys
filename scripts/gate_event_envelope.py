#!/usr/bin/env python3
"""gate-event-envelope — verify every Python event schema uses the v2 envelope.

Standard: governance/data-consistency-standard.md §3.
Policy:   governance/event-envelope-policy.json

A "domain event schema" is a Python class whose name contains "Event" or
"Envelope" (case-insensitive) AND whose body contains an ``event_type`` /
``eventType`` field definition.  Such a class is a **v1 violation** when it
lacks ``event_id`` / ``eventId``.

Modes
-----
baseline-pending  Scan everything; emit ``::warning`` for every finding; exit 0
                  always (the repo has not yet baselned v2 conformance).
ratchet           Exit 1 for any finding NOT in ``knownUnhandled``; emit
                  ``::warning`` for findings that ARE in ``knownUnhandled``.

The ``--report`` flag overrides: always exit 0 and emit ``::warning`` for
every finding regardless of mode.

Usage
-----
    python scripts/gate_event_envelope.py [--report] [root]

*root* defaults to ``.`` (repo root).
"""

import argparse
import os
import re
import sys
from typing import List, Tuple

# ---------------------------------------------------------------------------
# Bootstrap: add the scripts/ directory to the path so the shared library
# can be imported whether we are invoked from the repo root or from scripts/.
# ---------------------------------------------------------------------------
_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from event_gate_lib import (  # noqa: E402
    git_tracked_files,
    is_enforcing,
    load_policy,
    rel,
)

GATE_NAME = "gate-event-envelope"
POLICY_REL = "governance/event-envelope-policy.json"

DEFAULT_POLICY = {
    "mode": "ratchet",
    "knownUnhandled": [],
}

# Regex to find the start of a class definition whose name contains "Event" or
# "Envelope" (case-insensitive).
_CLASS_RE = re.compile(
    r"^(class\s+\w*(?:[Ee]vent|[Ee]nvelope)\w*\s*[:(])", re.MULTILINE
)

# Field presence checks (look for assignment or annotation patterns).
_HAS_EVENT_TYPE_RE = re.compile(
    r"\bevent_type\b|\beventType\b"
)
_HAS_EVENT_ID_RE = re.compile(
    r"\bevent_id\b|\beventId\b"
)


def _extract_class_body(source: str, class_start: int) -> str:
    """Return the body lines of a class starting at *class_start* in *source*.

    Collects lines until a new top-level class definition or EOF is reached.
    """
    lines = source[class_start:].splitlines()
    body_lines: List[str] = []
    # Skip the class declaration line itself.
    for line in lines[1:]:
        # A new top-level class (not indented) ends the current body.
        if re.match(r"^class\s", line):
            break
        body_lines.append(line)
    return "\n".join(body_lines)


def _scan_file(
    path: str,
) -> List[Tuple[str, int, str]]:
    """Scan *path* for v1 event envelope violations.

    Returns a list of ``(path, line_number, class_name)`` tuples.
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            source = fh.read()
    except OSError:
        return []

    violations: List[Tuple[str, int, str]] = []

    for m in _CLASS_RE.finditer(source):
        class_header = m.group(0)
        # Extract class name from header.
        name_match = re.search(r"class\s+(\w+)", class_header)
        if not name_match:
            continue
        class_name = name_match.group(1)

        # Determine line number of this class definition.
        line_no = source[: m.start()].count("\n") + 1

        body = _extract_class_body(source, m.start())

        # Only flag classes that have event_type/eventType (they are event classes).
        if not _HAS_EVENT_TYPE_RE.search(body):
            continue

        # If event_id/eventId is present this is v2-compliant — no violation.
        if _HAS_EVENT_ID_RE.search(body):
            continue

        violations.append((path, line_no, class_name))

    return violations


def run(root: str, report_only: bool) -> int:
    """Run the gate against *root*.  Returns the exit code."""
    policy_path = os.path.join(root, POLICY_REL)
    policy, policy_source = load_policy(policy_path, DEFAULT_POLICY)

    enforcing = is_enforcing(policy) and not report_only
    known: List[str] = policy.get("knownUnhandled", [])

    findings: List[Tuple[str, int, str]] = []
    for abs_path in git_tracked_files(root, ".py"):
        findings.extend(_scan_file(abs_path))

    if not findings:
        print(f"{GATE_NAME}: OK")
        return 0

    new_violations: List[Tuple[str, int, str]] = []
    for path, line_no, class_name in findings:
        file_rel = rel(path, root)
        key = f"{file_rel}:{line_no}"
        message = (
            f"{file_rel}:{line_no} class {class_name!r} has event_type but is "
            f"missing event_id — upgrade to envelope v2 "
            f"(eventId, aggregateType, aggregateId, aggregateVersion, occurredAt)"
        )
        if key in known:
            print(f"::warning title={GATE_NAME}::{message} [known-unhandled]")
        else:
            new_violations.append((path, line_no, class_name))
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
        help="Informational scan: always exit 0, emit ::warning for all findings.",
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=".",
        help="Repository root to scan (default: current directory).",
    )
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    sys.exit(run(root, report_only=args.report))


if __name__ == "__main__":
    main()
