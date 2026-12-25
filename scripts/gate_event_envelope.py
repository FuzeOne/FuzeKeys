#!/usr/bin/env python3
"""gate-event-envelope — every envelope class must carry v2 required fields.

Scans Python files for event envelope classes and checks they have the
required v2 fields: event_id (or eventId) AND one of (aggregate_id,
aggregateId, aggregate_type, aggregateType).

An "envelope-like" class is one that:
  - Has "Envelope" in its class name, OR
  - Has any of: event_type, eventType, schema_version, schemaVersion, topic
    as fields/attributes.

Violation key format: "relpath/file.py:ClassName"

Policy file: governance/event-envelope-policy.json

Usage: gate_event_envelope.py [root] [--report]
  root      repository root to scan (default: current directory)
  --report  print all findings and suggest a baseline, exit 0 always
"""
from __future__ import annotations

import argparse
import ast
import os
import sys
from typing import List

# Allow running as a script without installing the package
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.event_gate_lib import (  # noqa: E402
    apply_findings,
    load_policy,
    rel,
    tracked_files,
)

GATE = "event-envelope"
POLICY_FILE = "event-envelope-policy.json"

# Fields that make a class "envelope-like" (beyond name containing "Envelope")
ENVELOPE_TRIGGER_FIELDS = {
    "event_type", "eventType",
    "schema_version", "schemaVersion",
    "topic",
}

# Required v2 fields — must have event_id/eventId AND one of aggregate_id/etc.
EVENT_ID_FIELDS = {"event_id", "eventId"}
AGGREGATE_FIELDS = {"aggregate_id", "aggregateId", "aggregate_type", "aggregateType"}

# Directories to skip
_PRUNE = {
    ".git", "node_modules", "dist", "build", ".venv", "venv",
    "__pycache__", "coverage", ".next", ".turbo", ".cache", "target",
    "migrations", "alembic",
}


def _get_class_field_names(node: ast.ClassDef) -> set:
    """Extract field names from a class definition (assignments + annotations)."""
    names: set = set()
    for item in ast.walk(node):
        if isinstance(item, ast.AnnAssign):
            if isinstance(item.target, ast.Name):
                names.add(item.target.id)
        elif isinstance(item, ast.Assign):
            for t in item.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
        elif isinstance(item, ast.FunctionDef):
            # skip nested functions / methods — their local assignments are not fields
            if item is not node:
                continue
    return names


def _get_all_names_in_class(node: ast.ClassDef) -> set:
    """Return all Name ids and string constants directly in a class body
    (for catching field names in class-level __annotations__ or similar)."""
    names: set = set()
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
            names.add(child.target.id)
        elif isinstance(child, ast.Assign):
            for t in child.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
    return names


def _is_envelope_like(class_name: str, field_names: set) -> bool:
    """Return True if the class looks like an event envelope."""
    if "Envelope" in class_name:
        return True
    if field_names & ENVELOPE_TRIGGER_FIELDS:
        return True
    return False


def _has_v2_fields(field_names: set) -> bool:
    """Return True if the class has event_id/eventId AND an aggregate field."""
    has_event_id = bool(field_names & EVENT_ID_FIELDS)
    has_aggregate = bool(field_names & AGGREGATE_FIELDS)
    return has_event_id and has_aggregate


def scan_file(path: str, root: str) -> List[str]:
    """Scan a single Python file. Returns list of violation keys."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            source = fh.read()
    except OSError:
        return []

    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError:
        return []

    findings: List[str] = []
    file_rel = rel(root, path)

    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        field_names = _get_all_names_in_class(node)
        if not _is_envelope_like(node.name, field_names):
            continue
        if not _has_v2_fields(field_names):
            findings.append(f"{file_rel}:{node.name}")

    return findings


def scan(root: str) -> List[str]:
    """Scan all tracked Python files under root. Returns list of violation keys."""
    py_files = tracked_files(root, "*.py")
    findings: List[str] = []
    for path in py_files:
        # Skip pruned directories
        rel_path = rel(root, path)
        parts = set(rel_path.split("/"))
        if parts & _PRUNE:
            continue
        findings.extend(scan_file(path, root))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="gate-event-envelope: enforce envelope v2 field requirements"
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=".",
        help="Repository root to scan (default: current directory)",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Print all findings and suggest a baseline, exit 0",
    )
    args = parser.parse_args()
    root = os.path.abspath(args.root)

    policy = load_policy(root, "event-envelope")
    findings = scan(root)
    return apply_findings(findings, policy, GATE, report_only=args.report)


if __name__ == "__main__":
    sys.exit(main())
