#!/usr/bin/env python3
"""Shared library for data-consistency event gates.

Provides policy loading, ratchet/baseline-pending mode handling, and
common file scanning utilities for gate_event_envelope, gate_outbox,
and gate_idempotent_consumer.

Gate contract (all three gates share this shape):
  - mode=baseline-pending: full scan, warn on ALL findings, exit 0.
    Prints a suggested knownUnhandled baseline.
  - mode=ratchet: new violations (not in knownUnhandled) → exit 1;
    inherited debt (in knownUnhandled) → warn only;
    stale entry (in knownUnhandled but now compliant) → exit 1.
"""
from __future__ import annotations
import json
import os
import subprocess
from typing import Any


PRUNE_DIRS = {
    ".git", "node_modules", "dist", "build", ".venv", "venv", "vendor",
    "__pycache__", "coverage", ".next", ".terraform", ".turbo", ".cache",
    "out", "target", "storybook-static", "playwright-report", "test-results",
}


def load_policy(root: str, gate_name: str) -> dict[str, Any]:
    """Load governance/{gate_name}-policy.json.

    Returns a default baseline-pending policy when the file is absent.
    """
    path = os.path.join(root, "governance", f"{gate_name}-policy.json")
    if not os.path.isfile(path):
        return {"mode": "baseline-pending", "knownUnhandled": []}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def is_baseline_pending(policy: dict[str, Any]) -> bool:
    return policy.get("mode", "baseline-pending") == "baseline-pending"


def known_unhandled(policy: dict[str, Any]) -> list[str]:
    return list(policy.get("knownUnhandled", []) or [])


def python_source_files(root: str) -> list[str]:
    """Return tracked Python source files, pruning non-source dirs."""
    try:
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "--", "*.py"],
            capture_output=True, text=True, timeout=60,
        )
        if res.returncode == 0 and res.stdout.strip():
            files = [os.path.join(root, p) for p in res.stdout.splitlines() if p.strip()]
            return [
                f for f in files
                if not any(seg in PRUNE_DIRS for seg in f.replace("\\", "/").split("/"))
            ]
    except Exception:
        pass
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS]
        for fn in filenames:
            if fn.endswith(".py"):
                out.append(os.path.join(dirpath, fn))
    return sorted(out)


def apply_ratchet(
    findings: list[str],
    policy: dict[str, Any],
    gate_name: str,
) -> int:
    """Apply ratchet / baseline-pending logic. Returns exit code (0 or 1)."""
    known = set(known_unhandled(policy))
    baseline = is_baseline_pending(policy)

    # Stale entries: listed as known but no longer violating — must be removed.
    stale = sorted(k for k in known if k not in findings)
    for s in stale:
        print(
            f"::error title={gate_name}::{s} is listed in knownUnhandled but is "
            f"now compliant — remove it from governance/{gate_name}-policy.json"
        )

    new_violations = [f for f in findings if f not in known]
    inherited = [f for f in findings if f in known]

    for v in sorted(inherited):
        print(f"::warning title={gate_name}::[inherited] {v}")

    for v in sorted(new_violations):
        level = "warning" if baseline else "error"
        print(f"::{level} title={gate_name}::[new] {v}")

    if baseline:
        if new_violations:
            print(
                f"\n{gate_name}: {len(new_violations)} new violation(s) "
                f"(mode=baseline-pending — exits 0; add to knownUnhandled to suppress):"
            )
            for v in sorted(new_violations):
                print(f'    "{v}"')
        else:
            print(f"{gate_name}: OK (mode=baseline-pending)")
        # Stale entries are a config error even in baseline-pending.
        # "fail-closed rules apply in both modes" (harden-gate.yml).
        return 1 if stale else 0

    # ratchet mode
    if stale or new_violations:
        print(
            f"\n{gate_name} FAILED (mode=ratchet): "
            f"{len(new_violations)} new violation(s), "
            f"{len(stale)} stale knownUnhandled entry/entries."
        )
        return 1

    print(f"{gate_name}: OK")
    return 0
