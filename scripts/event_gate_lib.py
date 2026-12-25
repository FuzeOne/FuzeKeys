#!/usr/bin/env python3
"""Shared library for event-envelope, outbox, and idempotent-consumer gates.

Provides:
  load_policy      load a JSON policy file (fail-closed on missing/malformed)
  get_mode         extract the enforcement mode string
  get_known        extract the knownUnhandled set
  tracked_files    list git-tracked files matching glob patterns
  rel              path relative to root with forward slashes
  apply_findings   apply policy to a list of finding strings, return exit code
"""
from __future__ import annotations

import fnmatch
import json
import os
import subprocess
from typing import Any, Dict, List, Set


# ---------------------------------------------------------------------------
# Policy loading
# ---------------------------------------------------------------------------

def load_policy(root: str, gate_name: str) -> Dict[str, Any]:
    """Load governance/<gate_name>-policy.json relative to root.

    Returns {"mode": "fail", "knownUnhandled": []} on a missing file (fail-closed).
    Raises RuntimeError on malformed JSON (fail-closed).
    """
    path = os.path.join(root, "governance", f"{gate_name}-policy.json")
    if not os.path.isfile(path):
        return {"mode": "fail", "knownUnhandled": []}
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Malformed policy file {path}: {exc}"
        ) from exc


def get_mode(policy: Dict[str, Any]) -> str:
    """Return the enforcement mode: 'baseline-pending', 'ratchet', or 'fail'.

    Any unknown value is treated as 'fail' (fail-closed).
    """
    mode = policy.get("mode", "fail")
    if mode in ("baseline-pending", "ratchet", "fail"):
        return mode
    return "fail"


def get_known(policy: Dict[str, Any]) -> Set[str]:
    """Return the set of knownUnhandled entries from policy."""
    return set(policy.get("knownUnhandled", []))


# ---------------------------------------------------------------------------
# File discovery
# ---------------------------------------------------------------------------

def tracked_files(root: str, *patterns: str) -> List[str]:
    """Return git-tracked files under root matching any of the given glob patterns.

    Falls back to os.walk if git is unavailable or not in a git repo.
    Returns absolute paths.
    """
    try:
        result = subprocess.run(
            ["git", "ls-files"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            candidates = [
                os.path.join(root, p.strip())
                for p in result.stdout.splitlines()
                if p.strip()
            ]
        else:
            candidates = _walk_files(root)
    except Exception:  # noqa: BLE001
        candidates = _walk_files(root)

    if not patterns:
        return candidates

    matched: List[str] = []
    for path in candidates:
        rel_path = rel(root, path)
        for pat in patterns:
            if fnmatch.fnmatch(rel_path, pat) or fnmatch.fnmatch(os.path.basename(path), pat):
                matched.append(path)
                break
    return matched


def _walk_files(root: str) -> List[str]:
    """Recursively yield all files under root (fallback for no-git environments)."""
    _PRUNE = {
        ".git", "node_modules", "dist", "build", ".venv", "venv",
        "__pycache__", "coverage", ".next", ".turbo", ".cache", "target",
    }
    result: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _PRUNE]
        for fname in filenames:
            result.append(os.path.join(dirpath, fname))
    return result


def rel(root: str, path: str) -> str:
    """Return path relative to root using forward slashes."""
    try:
        r = os.path.relpath(path, root)
    except ValueError:
        return path.replace(os.sep, "/")
    return r.replace(os.sep, "/")


# ---------------------------------------------------------------------------
# Finding application
# ---------------------------------------------------------------------------

def apply_findings(
    findings: List[str],
    policy: Dict[str, Any],
    gate: str,
    report_only: bool = False,
) -> int:
    """Apply policy to a list of finding strings.

    Prints results and returns exit code 0 or 1.

    In report_only mode: always returns 0 (used for --report / --suggest-baseline).

    Mode semantics:
      baseline-pending  scan, print warnings, suggest baseline, exit 0 always
      ratchet           new violations (not in knownUnhandled) → exit 1
                        stale knownUnhandled entries (no longer match) → exit 1
                        entries still present just warn ("inherited debt")
      fail              every violation → exit 1
    """
    if report_only:
        for f in findings:
            print(f"  {f}")
        if findings:
            print()
            print("Suggested knownUnhandled baseline:")
            for f in sorted(findings):
                print(f'  "{f}",')
        return 0

    mode = get_mode(policy)
    known = get_known(policy)

    if mode == "baseline-pending":
        for f in findings:
            print(f"::warning title={gate}::{f}")
        if findings:
            print(
                f"\n[{gate}] baseline-pending — {len(findings)} finding(s). "
                "Set mode to 'ratchet' and populate knownUnhandled to enforce."
            )
            print("\nSuggested knownUnhandled baseline:")
            for f in sorted(findings):
                print(f'  "{f}",')
        return 0

    if mode == "ratchet":
        finding_set = set(findings)
        new_violations = finding_set - known
        stale_entries = known - finding_set

        exit_code = 0

        for f in sorted(finding_set & known):
            print(f"::warning title={gate}::[inherited debt] {f}")

        for f in sorted(new_violations):
            print(f"::error title={gate}::[new violation] {f}")
            exit_code = 1

        for f in sorted(stale_entries):
            print(
                f"::error title={gate}::[stale knownUnhandled] '{f}' "
                "is listed in knownUnhandled but no longer matches — remove it."
            )
            exit_code = 1

        if exit_code == 0 and not findings:
            print(f"[{gate}] ratchet: clean.")
        return exit_code

    # mode == "fail" (default / unknown)
    exit_code = 0
    for f in sorted(findings):
        print(f"::error title={gate}::{f}")
        exit_code = 1
    if exit_code == 0:
        print(f"[{gate}] pass.")
    return exit_code
