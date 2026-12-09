#!/usr/bin/env python3
"""Shared library for the data-consistency event gates.

Each gate loads a per-repo policy (governance/<gate>-policy.json). Two modes:

  baseline-pending  Full scan; prints warnings and a suggested baseline; exits 0.
                    This is the seeded mode — it never breaks CI on inherited debt.
                    Flip to 'ratchet' once the knownUnhandled list reflects reality.

  ratchet           Full scan; NEW violations (not in knownUnhandled) fail immediately.
                    Inherited debt (in knownUnhandled) warns but passes. An entry in
                    knownUnhandled that is now compliant FAILS (shrink-only list).
                    Fail-closed: a malformed policy also fails.

Usage: imported by gate_event_envelope.py, gate_outbox.py, gate_idempotent_consumer.py.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any, Dict, List, Sequence

DEFAULT_POLICY: Dict[str, Any] = {
    "mode": "baseline-pending",
    "knownUnhandled": [],
}

VALID_MODES = frozenset({"baseline-pending", "ratchet"})


def load_policy(root: str, policy_file: str) -> Dict[str, Any]:
    """Load a gate policy file; fall back to baseline-pending defaults if absent."""
    path = os.path.join(root, "governance", policy_file)
    if not os.path.isfile(path):
        return dict(DEFAULT_POLICY)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        _fatal(f"cannot read {path}: {exc}")
    if not isinstance(data, dict):
        _fatal(f"{path}: expected a JSON object, got {type(data).__name__}")
    mode = data.get("mode", "")
    if mode not in VALID_MODES:
        _fatal(
            f"{path}: invalid mode {mode!r} — must be one of "
            + ", ".join(sorted(VALID_MODES))
        )
    if "knownUnhandled" not in data:
        data["knownUnhandled"] = []
    if not isinstance(data["knownUnhandled"], list):
        _fatal(f"{path}: 'knownUnhandled' must be a list")
    return data


def git_ls_files(root: str, *patterns: str) -> List[str]:
    """Return tracked files matching the given patterns (or all if none given)."""
    cmd = ["git", "ls-files"]
    if patterns:
        cmd.extend(patterns)
    result = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    return [f for f in result.stdout.splitlines() if f]


def emit_findings(
    gate_name: str,
    findings: Sequence[str],
    policy: Dict[str, Any],
    report_only: bool = False,
) -> int:
    """
    Emit findings and return an exit code.

    findings     — list of finding strings (file paths or descriptors)
    policy       — loaded policy dict (mode + knownUnhandled)
    report_only  — if True, always return 0 (--report mode)

    Exit 0 = clean (or baseline-pending / report-only); 1 = actionable violation.
    """
    mode = policy.get("mode", "baseline-pending")
    known: List[str] = policy.get("knownUnhandled", [])
    known_set = set(known)
    findings_set = set(findings)

    new_violations = [f for f in findings if f not in known_set]
    stale_entries = [k for k in known if k not in findings_set]

    for f in findings:
        marker = "known-unhandled" if f in known_set else "finding"
        print(f"::warning title={gate_name}::[{marker}] {f}")

    for s in stale_entries:
        print(
            f"::error title={gate_name}::[stale-entry] '{s}' is now compliant"
            " — remove it from knownUnhandled (the list is shrink-only)"
        )

    if report_only:
        _suggest_baseline(gate_name, findings)
        return 0

    if mode == "baseline-pending":
        if findings or stale_entries:
            print(
                f"::warning title={gate_name}::"
                "mode=baseline-pending — findings above are advisory;"
                " add them to knownUnhandled then set mode=ratchet once addressed"
            )
            _suggest_baseline(gate_name, findings)
        return 0

    # ratchet mode — fail on new violations or stale entries
    if new_violations or stale_entries:
        return 1
    return 0


def _suggest_baseline(gate_name: str, findings: Sequence[str]) -> None:
    if not findings:
        return
    print(f"# {gate_name}: suggested knownUnhandled baseline:")
    for f in sorted(set(findings)):
        print(f"#   {json.dumps(f)}")


def _fatal(msg: str) -> None:
    print(f"::error::{msg}", file=sys.stderr)
    sys.exit(1)
