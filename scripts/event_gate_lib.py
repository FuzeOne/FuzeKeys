#!/usr/bin/env python3
"""Shared utilities for the data-consistency event gates.

Used by gate_event_envelope, gate_outbox, and gate_idempotent_consumer.
"""
from __future__ import annotations
import json
import os
import re
import subprocess

PRUNE_DIRS = {
    ".git", "node_modules", "dist", "build", ".venv", "venv", "vendor",
    "__pycache__", "coverage", ".next", ".terraform", ".turbo", ".cache",
    "out", "target", "storybook-static", "playwright-report", "test-results",
}


def python_files(root: str):
    """Yield paths of .py source files under root (tracked via git, skips build dirs)."""
    try:
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "--", "*.py"],
            capture_output=True, text=True, timeout=60,
        )
        if res.returncode == 0 and res.stdout.strip():
            for rel in res.stdout.splitlines():
                rel = rel.strip()
                if rel and not any(seg in PRUNE_DIRS for seg in rel.split("/")):
                    yield os.path.join(root, rel)
            return
    except Exception:
        pass
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS]
        for fn in filenames:
            if fn.endswith(".py"):
                yield os.path.join(dirpath, fn)


def scan_pattern(root: str, pattern: re.Pattern) -> list[tuple[str, int, str]]:
    """Return (rel_path, lineno, line) for every match of `pattern` in Python files."""
    hits: list[tuple[str, int, str]] = []
    for path in python_files(root):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                for lineno, line in enumerate(f, 1):
                    if pattern.search(line):
                        rel = os.path.relpath(path, root)
                        hits.append((rel, lineno, line.rstrip()))
        except OSError:
            pass
    return hits


def load_policy(path: str) -> dict:
    """Load a JSON policy file; return {} on missing file or parse error."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def apply_ratchet(
    findings: list[str],
    policy: dict,
    gate_name: str,
    *,
    report_only: bool = False,
) -> int:
    """Print findings and return exit code per ratchet rules.

    baseline-pending: print all findings as warnings, suggest baseline, exit 0.
    ratchet: new findings (not in knownUnhandled) → error + exit 1;
             stale knownUnhandled entries (now compliant) → error + exit 1.
    report_only overrides to exit 0 in both modes.
    """
    mode = policy.get("mode", "ratchet")
    known = set(policy.get("knownUnhandled", []))

    new_findings = [f for f in findings if f not in known]
    stale = [k for k in known if k not in set(findings)]

    if mode == "baseline-pending":
        for f in findings:
            print(f"::warning title={gate_name}::{f}")
        if findings:
            print(
                f"\n{gate_name} [baseline-pending]: {len(findings)} finding(s). "
                "Flip mode to 'ratchet' and add findings to knownUnhandled to begin ratcheting."
            )
        return 0

    # ratchet mode
    for f in findings:
        if f in known:
            print(f"::warning title={gate_name}::[known] {f}")
        else:
            print(f"::error title={gate_name}::[NEW] {f}")
    for k in stale:
        print(
            f"::error title={gate_name}::[stale] knownUnhandled entry '{k}' is now compliant"
            " — remove it (shrink-only)"
        )

    fail = bool(new_findings or stale)
    if fail and not report_only:
        return 1
    return 0
