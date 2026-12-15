#!/usr/bin/env python3
"""gate-event-envelope — enforce envelope v2 fields on domain event schemas.

Every class whose name contains "Envelope" (case-insensitive) in a file that
looks like it defines event schemas must carry at least the three required
envelope v2 fields:

  event_id  / eventId          — idempotency key
  aggregate_id  / aggregateId  — the entity being described
  aggregate_type / aggregateType — the entity kind (e.g. "user", "org")

If NO such classes are found the gate exits 0 (vacuous pass).  The intent is
to catch schemas that *name* themselves as envelopes but forget one of the three
structural identity fields that the data-consistency standard (§4 / §6) requires.

Policy: governance/event-envelope-policy.json
Usage:  gate_event_envelope.py [root] [--report]
Exit 0 = pass / vacuous / baseline-pending; exit 1 = ratchet violation.
"""
from __future__ import annotations

import os
import re
import sys
from typing import List

# Ensure the scripts/ directory is importable when invoked directly.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from event_gate_lib import git_ls_files, run_gate  # noqa: E402

POLICY_NAME = "event-envelope"

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

# File selection: Python files inside any "events/" directory or whose name
# matches *event*schema*.py / *event*envelope*.py patterns.
_EVENTS_DIR_RE = re.compile(r"(^|[/\\])events[/\\]", re.I)
_EVENT_FILE_RE = re.compile(r"event.*(schema|envelope).*\.py$", re.I)

# Class definition whose name contains "envelope" (case-insensitive)
_CLASS_RE = re.compile(r"^class\s+(\w+)\s*[\(:]", re.M)
_ENVELOPE_NAME_RE = re.compile(r"envelope", re.I)

# Field annotation patterns (snake_case and camelCase)
_FIELD_RE = re.compile(
    r"^\s{0,16}(event_id|eventId|aggregate_id|aggregateId|aggregate_type|aggregateType)\s*[=:]\s*",
    re.M,
)

# Match a field annotation: optional whitespace, field name, then `:` or `=`
# This avoids false-positives from comments that mention the field name.
# Pattern: beginning of line, optional indent, field name, colon or equals.
REQUIRED_FIELDS = [
    (
        re.compile(r"^\s*(event_id|eventId)\s*[=:]", re.M),
        "event_id / eventId",
    ),
    (
        re.compile(r"^\s*(aggregate_id|aggregateId)\s*[=:]", re.M),
        "aggregate_id / aggregateId",
    ),
    (
        re.compile(r"^\s*(aggregate_type|aggregateType)\s*[=:]", re.M),
        "aggregate_type / aggregateType",
    ),
]


# ---------------------------------------------------------------------------
# File discovery
# ---------------------------------------------------------------------------

def _is_event_schema_file(root: str, abs_path: str) -> bool:
    rel = os.path.relpath(abs_path, root).replace("\\", "/")
    if _EVENTS_DIR_RE.search(rel):
        return True
    if _EVENT_FILE_RE.search(os.path.basename(rel)):
        return True
    return False


def _candidate_files(root: str) -> List[str]:
    all_py = git_ls_files(root, ["*.py", "**/*.py"])
    return [f for f in all_py if _is_event_schema_file(root, f)]


# ---------------------------------------------------------------------------
# Scan
# ---------------------------------------------------------------------------

def _extract_class_body(source: str, class_start: int) -> str:
    """Return the lines belonging to the class starting at *class_start*.

    Heuristic: collect lines until we see another top-level definition or EOF.
    Good enough for detecting field annotations without a full AST parse.
    """
    lines = source[class_start:].splitlines()
    body_lines = [lines[0]]
    for line in lines[1:]:
        # Stop at the next top-level class/def (no leading whitespace, starts keyword)
        if line and not line[0].isspace() and re.match(r"^(class|def|async\s+def)\s", line):
            break
        body_lines.append(line)
    return "\n".join(body_lines)


def scan(root: str) -> List[str]:
    """Return a list of finding strings for envelope classes missing required fields."""
    findings: List[str] = []
    candidates = _candidate_files(root)

    envelope_classes_found = False

    for abs_path in candidates:
        rel = os.path.relpath(abs_path, root).replace("\\", "/")
        try:
            with open(abs_path, "r", encoding="utf-8", errors="ignore") as fh:
                source = fh.read()
        except OSError:
            continue

        for m in _CLASS_RE.finditer(source):
            class_name = m.group(1)
            if not _ENVELOPE_NAME_RE.search(class_name):
                continue
            envelope_classes_found = True
            body = _extract_class_body(source, m.start())
            for field_re, field_label in REQUIRED_FIELDS:
                if not field_re.search(body):
                    findings.append(
                        f"{rel}::{class_name} — missing required envelope v2 field: {field_label}"
                    )

    if not envelope_classes_found:
        # Vacuous pass: nothing to check
        return []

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
