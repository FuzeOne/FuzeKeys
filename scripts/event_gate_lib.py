#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
from typing import List, NamedTuple, Optional

PRUNE_DIRS = {
    ".git", ".claude", "node_modules", "dist", "build", ".venv", "venv", "vendor", "__pycache__",
    "coverage", ".next", ".terraform", ".turbo", ".cache", "out", "target",
    "storybook-static", "playwright-report", "test-results",
}


def candidate_files(root: str, patterns: List[str]) -> List[str]:
    try:
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "--", *patterns],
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
    suffixes = tuple(p.lstrip("*") for p in patterns)
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS]
        for fn in filenames:
            if fn.endswith(suffixes):
                out.append(os.path.join(dirpath, fn))
    return out


class Policy(NamedTuple):
    mode: str
    known_unhandled: List[str]
    non_vacuity_floor: int
    extra: dict


def load_policy(path: str) -> Policy:
    if not os.path.isfile(path):
        return Policy(mode="baseline-pending", known_unhandled=[], non_vacuity_floor=0, extra={})
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return Policy(mode="baseline-pending", known_unhandled=[], non_vacuity_floor=0, extra={})
    mode = data.get("mode", "baseline-pending")
    known = list(data.get("knownUnhandled", []))
    floor = int(data.get("nonVacuityFloor", 0))
    extra = {k: v for k, v in data.items() if k not in ("mode", "knownUnhandled", "nonVacuityFloor")}
    return Policy(mode=mode, known_unhandled=known, non_vacuity_floor=floor, extra=extra)


def evaluate(
    gate_name: str,
    findings: List[str],
    policy: Policy,
    *,
    report_only: bool = False,
) -> int:
    if policy.mode == "baseline-pending":
        if findings:
            print(f"{gate_name}: {len(findings)} finding(s) (baseline-pending — not enforcing)")
            for f in findings:
                print(f"  ~ {f}")
            print(f"\nSuggested baseline — add to governance policy knownUnhandled:")
            for f in findings:
                print(f'  "{f}"')
        else:
            print(f"{gate_name}: OK (no findings)")
        return 0

    known_set = set(policy.known_unhandled)
    new_findings = [f for f in findings if f not in known_set]
    stale_entries = [k for k in policy.known_unhandled if k not in set(findings)]

    if findings:
        for f in findings:
            if f in known_set:
                print(f"  ~ (known) {f}")
            else:
                print(f"  x {f}")
    else:
        print(f"{gate_name}: OK (no findings)")

    exit_code = 0

    if new_findings and not report_only:
        print(f"\n{gate_name}: {len(new_findings)} new finding(s) — FAIL")
        exit_code = 1

    if stale_entries and not report_only:
        for s in stale_entries:
            print(f"  stale knownUnhandled entry: {s!r} — remove it")
        exit_code = 1

    return exit_code
