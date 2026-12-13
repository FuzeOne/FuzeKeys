#!/usr/bin/env python3
"""Shared library for the data-consistency event gates.

Three gates (gate_event_envelope, gate_outbox, gate_idempotent_consumer) share
this library. Each gate has its own policy file (governance/<gate>-policy.json)
with mode: "baseline-pending" | "ratchet" and a knownUnhandled list.

Mode semantics:
  baseline-pending  Full scan, print warnings and suggested knownUnhandled entries, exit 0.
                    Use this until the repo has baselined the existing state.
  ratchet           Enforce. New violations (outside knownUnhandled) fail immediately.
                    Listed entries that are NOW compliant also fail (shrink-only).
                    Pre-existing listed violations warn and exit 0.

Fail-closed rules apply in both modes: a missing or unreadable policy file is
treated as {mode: "ratchet", knownUnhandled: []}, the strictest posture.
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import List, Tuple


def load_policy(policy_path: str) -> dict:
    """Load a gate policy file. Returns strict default on any failure."""
    if not os.path.isfile(policy_path):
        return {"mode": "ratchet", "knownUnhandled": []}
    try:
        with open(policy_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {"mode": "ratchet", "knownUnhandled": []}
        return data
    except Exception:
        return {"mode": "ratchet", "knownUnhandled": []}


def is_baseline_pending(policy: dict) -> bool:
    """Return True if the policy is in baseline-pending mode (never enforcing)."""
    return policy.get("mode") == "baseline-pending"


def tracked_py_files(root: str) -> List[str]:
    """Return tracked Python files in the repo (via git ls-files or os.walk fallback)."""
    PRUNE = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
    try:
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "--", "*.py"],
            capture_output=True, text=True, timeout=30,
        )
        if res.returncode == 0 and res.stdout.strip():
            return [
                os.path.join(root, p)
                for p in res.stdout.splitlines()
                if p.strip()
            ]
    except Exception:
        pass
    out: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE]
        for fn in filenames:
            if fn.endswith(".py"):
                out.append(os.path.join(dirpath, fn))
    return out


def apply_ratchet(
    findings: List[str],
    policy: dict,
) -> Tuple[List[str], List[str], List[str]]:
    """Split findings into ratchet buckets.

    Returns (new_violations, stale_known, still_known):
      new_violations:  findings NOT in knownUnhandled  -> fail
      stale_known:     knownUnhandled entries no longer in findings  -> fail (shrink)
      still_known:     knownUnhandled entries still present  -> warn only
    """
    known = set(policy.get("knownUnhandled") or [])
    finding_set = set(findings)
    new_violations = [f for f in findings if f not in known]
    stale_known = [k for k in sorted(known) if k not in finding_set]
    still_known = [k for k in sorted(known) if k in finding_set]
    return new_violations, stale_known, still_known


def report_and_exit(
    findings: List[str],
    policy: dict,
    label: str,
    report_mode: bool = False,
) -> int:
    """Print findings and return an exit code.

    report_mode=True  : always exits 0 (the --report / dry-run step).
    baseline-pending  : always exits 0 (scan and suggest; never enforce).
    ratchet           : exits 1 on new violations or stale knownUnhandled entries.
    """
    if report_mode or is_baseline_pending(policy):
        if findings:
            mode_label = "baseline-pending" if is_baseline_pending(policy) else "report"
            print(
                f"::warning title={label}::{len(findings)} finding(s) "
                f"({mode_label} — not enforcing)"
            )
            for f in findings:
                print(f"  {f}")
            print(
                f"\nSuggested knownUnhandled baseline (copy into the policy file):"
            )
            print(json.dumps(sorted(findings), indent=2))
        else:
            print(f"{label}: 0 findings")
        return 0

    new_violations, stale_known, still_known = apply_ratchet(findings, policy)

    if still_known:
        print(
            f"::warning title={label}::"
            f"{len(still_known)} pre-existing violation(s) in knownUnhandled (warn only):"
        )
        for k in still_known:
            print(f"  {k}")

    failed = False

    if stale_known:
        print(
            f"::error title={label}::"
            f"{len(stale_known)} knownUnhandled entry(s) are now compliant but not removed "
            f"(knownUnhandled must only shrink):"
        )
        for k in stale_known:
            print(f"  {k}")
        failed = True

    if new_violations:
        print(
            f"::error title={label}::"
            f"{len(new_violations)} NEW violation(s) not in knownUnhandled:"
        )
        for v in new_violations:
            print(f"  {v}")
        failed = True

    if not failed:
        print(f"{label}: OK (ratchet mode, {len(still_known)} pre-existing warned)")
    return 1 if failed else 0
