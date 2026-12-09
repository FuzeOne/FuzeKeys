#!/usr/bin/env python3
"""Shared library for data-consistency event gates.

Used by gate_event_envelope, gate_outbox, gate_idempotent_consumer.

Policy file: governance/<gate_name>-policy.json
  {
    "mode": "baseline-pending" | "ratchet" | "fail",
    "knownUnhandled": ["rel/path.py:finding-key", ...],
    "note": "..."
  }

Mode semantics
  baseline-pending  Full scan; print findings as warnings; exit 0.
                    Use until a baseline is established and committed.
  ratchet           Fail only on violations NOT in knownUnhandled.
                    Remove entries once the code is compliant.
  fail (default)    Fail on ANY violation. Applied when the policy file
                    is absent — absent policy = strictest posture.
"""
from __future__ import annotations

import json
import os

PRUNE_DIRS = {
    ".git", "node_modules", "dist", "build", ".venv", "venv",
    "__pycache__", "vendor", "coverage", ".next", ".terraform",
    ".turbo", ".cache", "out", "target", "storybook-static",
    "playwright-report", "test-results",
}


def read_policy(root: str, gate_name: str) -> dict:
    """Read governance/<gate_name>.json; return dict with mode + knownUnhandled.

    gate_name is the full policy file basename without extension, e.g.
    "event-envelope-policy" → governance/event-envelope-policy.json.

    Absent file → mode=fail (fail-closed: no policy is the strictest posture).
    """
    path = os.path.join(root, "governance", f"{gate_name}.json")
    if not os.path.isfile(path):
        return {"mode": "fail", "knownUnhandled": []}
    with open(path, encoding="utf-8") as fh:
        try:
            p = json.load(fh)
        except json.JSONDecodeError as exc:
            raise SystemExit(
                f"::error title={gate_name}::{path} is not valid JSON: {exc}"
            ) from exc
    p.setdefault("mode", "fail")
    p.setdefault("knownUnhandled", [])
    return p


def walk_py_files(root: str):
    """Yield (abs_path, rel_path, content) for every .py file under root."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in sorted(dirnames) if d not in PRUNE_DIRS]
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            abs_path = os.path.join(dirpath, fn)
            rel_path = os.path.relpath(abs_path, root)
            try:
                with open(abs_path, encoding="utf-8", errors="replace") as fh:
                    content = fh.read()
            except OSError:
                continue
            yield abs_path, rel_path, content


def read_data_contract(root: str) -> dict | None:
    """Return parsed data-contract.json or None if absent."""
    for rel in ("data-contract.json", os.path.join(".fuze", "data-contract.json")):
        p = os.path.join(root, rel)
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)
    return None


def apply_policy(
    findings: list[str],
    policy: dict,
    *,
    report_only: bool = False,
) -> tuple[int, list[str], list[str]]:
    """Return (exit_code, new_findings, stale_known).

    exit_code=0 means pass, exit_code=1 means fail.

    Stale entries in knownUnhandled (finding no longer present) always cause
    exit_code=1 regardless of mode — a cleaned-up violation must be removed
    from the list, or the list itself becomes a lie.
    """
    if report_only:
        return 0, findings, []

    mode = policy.get("mode", "fail")
    if mode == "baseline-pending":
        return 0, findings, []

    known_set = set(policy.get("knownUnhandled", []))
    finding_set = set(findings)

    stale = sorted(known_set - finding_set)
    new = sorted(finding_set - known_set)

    if stale or (mode == "fail" and findings) or (mode == "ratchet" and new):
        return 1, new, stale
    return 0, [], []
