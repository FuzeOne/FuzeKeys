#!/usr/bin/env python3
"""Shared library for the data-consistency event gates.

Policy file format (governance/<gate>-policy.json):
  {
    "mode": "baseline-pending",   # or "ratchet"
    "knownUnhandled": [],         # "path/to/file.py:line" strings — known debt
    "allowedPaths": []            # (outbox/consumer gates) module paths that may use the raw API
  }

baseline-pending: scan everything, print warnings, suggest baseline, exit 0.
ratchet:
  - new offender (not in knownUnhandled) → ::error + exit 1
  - known debt (in knownUnhandled) → ::warning
  - listed entry now compliant → ::error + exit 1 (remove stale entry)
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import List, NamedTuple, Optional


PRUNE_DIRS = {
    ".git", "node_modules", "dist", "build", ".venv", "venv", "vendor",
    "__pycache__", "coverage", ".next", ".terraform", ".turbo", ".cache",
    "out", "target", "storybook-static", "playwright-report", "test-results",
    "modules", "mobile",
}


class Finding(NamedTuple):
    path: str    # repo-relative path
    line: int    # 1-based
    text: str    # the offending line (stripped)
    detail: str  # human description


def _git_ls_py(root: str) -> Optional[List[str]]:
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
    return None


def scan_py_files(root: str) -> List[str]:
    """Return absolute paths to Python source files (tracked or walked)."""
    tracked = _git_ls_py(root)
    if tracked is not None:
        return sorted(tracked)
    out: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS]
        for fn in filenames:
            if fn.endswith(".py"):
                out.append(os.path.join(dirpath, fn))
    return sorted(out)


def load_policy(root: str, gate_name: str) -> dict:
    """Load governance/<gate_name>-policy.json; return baseline-pending default on any failure."""
    path = os.path.join(root, "governance", f"{gate_name}-policy.json")
    if not os.path.isfile(path):
        return {"mode": "baseline-pending", "knownUnhandled": [], "allowedPaths": []}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("policy is not a JSON object")
        return data
    except Exception as exc:
        print(f"::warning title={gate_name}::could not parse {path}: {exc}; using baseline-pending")
        return {"mode": "baseline-pending", "knownUnhandled": [], "allowedPaths": []}


def _key(f: Finding) -> str:
    return f"{f.path}:{f.line}"


def run_gate(
    gate_name: str,
    findings: List[Finding],
    policy: dict,
    report_only: bool = False,
) -> int:
    """Apply ratchet logic and return exit code (0 or 1)."""
    mode = policy.get("mode", "baseline-pending")
    known = set(policy.get("knownUnhandled") or [])
    keys = {_key(f) for f in findings}

    if report_only or mode == "baseline-pending":
        for f in findings:
            print(f"::warning title={gate_name}::{f.path}:{f.line}: {f.detail}")
            print(f"  {f.text}")
        if findings:
            print(f"\n{gate_name}: {len(findings)} finding(s) — baseline-pending, no failure.")
            print("Suggested knownUnhandled baseline:")
            print(json.dumps(sorted(_key(f) for f in findings), indent=2))
        else:
            print(f"{gate_name}: no findings — clean.")
        return 0

    # ratchet mode
    errors: List[str] = []
    warnings: List[str] = []

    for f in findings:
        k = _key(f)
        if k in known:
            warnings.append(f"known-debt {k}: {f.detail}")
        else:
            errors.append(f"new-offender {k}: {f.detail}\n  {f.text}")

    for k in sorted(known):
        if k not in keys:
            errors.append(
                f"stale-baseline '{k}' is listed in knownUnhandled but no longer offends. "
                f"Remove it from governance/{gate_name}-policy.json."
            )

    for w in warnings:
        print(f"::warning title={gate_name}::{w}")
    for e in errors:
        print(f"::error title={gate_name}::{e}")

    if errors:
        print(f"\n{gate_name}: FAIL — {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1
    print(f"\n{gate_name}: PASS — {len(warnings)} tracked debt item(s)")
    return 0
