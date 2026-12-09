#!/usr/bin/env python3
"""event_gate_lib.py — shared helpers for the data-consistency event gates.

Shared by:
  scripts/gate_event_envelope.py
  scripts/gate_outbox.py
  scripts/gate_idempotent_consumer.py

Policy format (governance/<gate>-policy.json):
  {
    "mode": "baseline-pending" | "ratchet",
    "floor": 0,
    "runtimePaths": [],       # optional — paths exempt from outbox/consumer checks
    "knownUnhandled": []      # "file:line" strings for ratchet baseline
  }

Modes:
  baseline-pending  Full scan runs; findings printed as warnings; always exit 0.
  ratchet           New findings not in knownUnhandled → exit 1.
                    knownUnhandled entries now clean → exit 1 (stale, must be removed).
                    Otherwise → exit 0.

Missing policy file → fail-closed (ratchet, empty knownUnhandled).
--report flag → always exit 0, prints full scan results.
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import NamedTuple

PRUNE_DIRS = {
    ".git", "node_modules", "dist", "build", ".venv", "venv", "vendor",
    "__pycache__", "coverage", ".next", ".terraform", ".turbo", ".cache",
    "out", "target", "storybook-static", "playwright-report", "test-results",
    "modules",  # vendored submodules — never part of this repo's code
}

TEST_DIR_SEGMENTS = {"tests", "__tests__", "test"}


class Finding(NamedTuple):
    file: str   # relative path
    line: int   # 1-based line number
    text: str   # description


def load_policy(gate_name: str, root: str) -> dict:
    """Load governance/<gate_name>.json.

    gate_name is the full policy file stem, e.g. "event-envelope-policy".
    Returns fail-closed defaults (ratchet, empty) if the file is absent or unreadable.
    """
    path = os.path.join(root, "governance", f"{gate_name}.json")
    if not os.path.isfile(path):
        return {"mode": "ratchet", "floor": 0, "runtimePaths": [], "knownUnhandled": []}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {"mode": "ratchet", "floor": 0, "runtimePaths": [], "knownUnhandled": []}
        # Fill in missing keys with safe defaults
        data.setdefault("mode", "ratchet")
        data.setdefault("floor", 0)
        data.setdefault("runtimePaths", [])
        data.setdefault("knownUnhandled", [])
        return data
    except Exception:
        return {"mode": "ratchet", "floor": 0, "runtimePaths": [], "knownUnhandled": []}


def scan_py_sources(root: str, exclude_tests: bool = True) -> list[str]:
    """Return tracked Python file paths relative to root.

    Uses ``git ls-files`` for the tracked-files list; falls back to os.walk
    when git is unavailable. Always excludes PRUNE_DIRS (including ``modules/``).
    When exclude_tests is True also excludes files whose basename starts with
    ``test_`` and files inside test directories.
    """
    try:
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "--", "*.py", "**/*.py"],
            capture_output=True, text=True, timeout=60,
        )
        if res.returncode == 0:
            files = [p.strip() for p in res.stdout.splitlines() if p.strip()]
        else:
            files = _walk_py(root)
    except Exception:
        files = _walk_py(root)

    out = []
    for rel in files:
        rel_norm = rel.replace("\\", "/")
        # Exclude any file under a pruned directory
        parts = rel_norm.split("/")
        if any(seg in PRUNE_DIRS for seg in parts):
            continue
        if exclude_tests:
            basename = parts[-1]
            if basename.startswith("test_") or basename.endswith("_test.py"):
                continue
            if any(seg in TEST_DIR_SEGMENTS for seg in parts[:-1]):
                continue
        out.append(rel_norm)
    return out


def _walk_py(root: str) -> list[str]:
    """os.walk fallback for when git is unavailable."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS]
        for fn in filenames:
            if fn.endswith(".py"):
                abs_path = os.path.join(dirpath, fn)
                out.append(os.path.relpath(abs_path, root).replace("\\", "/"))
    return out


def apply_policy(
    findings: list[Finding],
    policy: dict,
    gate_name: str,
    report_only: bool = False,
) -> int:
    """Apply the policy to the finding list and return the exit code.

    report_only=True  → always return 0 (the --report flag).
    baseline-pending  → print warnings, return 0.
    ratchet           → new findings not in knownUnhandled → return 1;
                        stale knownUnhandled entries → return 1;
                        otherwise → return 0.
    """
    mode = policy.get("mode", "ratchet")
    known: set[str] = set(policy.get("knownUnhandled") or [])

    finding_keys = {f"{f.file}:{f.line}" for f in findings}

    if report_only:
        _print_report(gate_name, findings, mode)
        return 0

    if mode == "baseline-pending":
        if findings:
            print(f"{gate_name}: {len(findings)} finding(s) [mode=baseline-pending — warnings only, exit 0]")
            for f in findings:
                print(f"  ! {f.file}:{f.line} — {f.text}")
            print(
                f"\nTo enforce: flip mode to 'ratchet' in governance/{gate_name}-policy.json "
                f"and list existing findings in knownUnhandled."
            )
        else:
            print(f"{gate_name}: OK (mode=baseline-pending, 0 findings)")
        return 0

    # ratchet mode
    new_findings = [f for f in findings if f"{f.file}:{f.line}" not in known]
    stale_known = sorted(known - finding_keys)

    exit_code = 0

    if new_findings:
        print(f"\n{gate_name}: {len(new_findings)} NEW finding(s) (not in knownUnhandled)\n")
        for f in new_findings:
            print(f"  x {f.file}:{f.line} — {f.text}")
        print(
            f"\nTo baseline: add the finding keys above to knownUnhandled in "
            f"governance/{gate_name}-policy.json, or fix the violations."
        )
        exit_code = 1

    if stale_known:
        print(f"\n{gate_name}: {len(stale_known)} stale knownUnhandled entry/entries (now clean — must be removed)\n")
        for key in stale_known:
            print(f"  x stale: {key}")
        print(
            f"\nRemove these entries from knownUnhandled in governance/{gate_name}-policy.json."
        )
        exit_code = 1

    if exit_code == 0:
        total = len(findings)
        kept = total - len(new_findings)
        print(f"{gate_name}: OK (ratchet, {kept} known finding(s), 0 new)")

    return exit_code


def _print_report(gate_name: str, findings: list[Finding], mode: str) -> None:
    print(f"{gate_name}: --report (mode={mode}, {len(findings)} finding(s))")
    if findings:
        for f in findings:
            print(f"  {f.file}:{f.line} — {f.text}")
    else:
        print("  (none)")
