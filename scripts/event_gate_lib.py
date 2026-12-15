#!/usr/bin/env python3
"""event_gate_lib — shared infrastructure for the three event-consistency gates.

Gate modes
----------
baseline-pending (default)
    The gate scans everything, prints any findings as warnings, but exits 0.
    Use during the initial rollout period before you have established a clean
    baseline.  Policy files default to this mode so repos that have just had
    the gates bootstrapped never fail on day one.

ratchet
    The gate compares each finding against `knownUnhandled` in the policy:
    * A finding whose key is in `knownUnhandled` → warning (inherited, not new).
    * A finding whose key is NOT in `knownUnhandled` → error, exit 1.
    * An entry in `knownUnhandled` with no corresponding finding → stale entry,
      exit 1 (ratchet: you resolved it, now remove it from the list).

Callers (gate_*.py scripts) provide a `scan_fn(root) -> list[str]` that returns
a list of human-readable finding strings.  The finding strings are also used as
the lookup keys in `knownUnhandled`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Callable, List


# ---------------------------------------------------------------------------
# Policy loading
# ---------------------------------------------------------------------------

_DEFAULT_POLICY = {
    "version": 1,
    "mode": "baseline-pending",
    "knownUnhandled": [],
}


def load_policy(root: str, name: str) -> dict:
    """Load ``governance/{name}-policy.json``.

    Returns the default baseline-pending policy if the file does not exist or
    cannot be parsed, so gates never hard-fail on a missing policy file.
    """
    path = os.path.join(root, "governance", f"{name}-policy.json")
    if not os.path.isfile(path):
        return dict(_DEFAULT_POLICY)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        # Ensure required keys are present
        policy = dict(_DEFAULT_POLICY)
        policy.update(data)
        return policy
    except Exception as exc:  # pragma: no cover
        print(f"[event-gate-lib] WARNING: could not load {path}: {exc}", file=sys.stderr)
        return dict(_DEFAULT_POLICY)


def is_baseline_pending(policy: dict) -> bool:
    """Return True when the policy mode is NOT ratchet."""
    return policy.get("mode", "baseline-pending") != "ratchet"


# ---------------------------------------------------------------------------
# File discovery
# ---------------------------------------------------------------------------

PRUNE_DIRS = {
    ".git", "node_modules", "dist", "build", ".venv", "venv", "vendor",
    "__pycache__", "coverage", ".next", ".terraform", ".turbo", ".cache",
    "out", "target", "storybook-static", "playwright-report", "test-results",
}


def git_ls_files(root: str, patterns: List[str]) -> List[str]:
    """Return absolute paths of tracked files matching any of *patterns*.

    Uses ``git ls-files`` when inside a git repo for speed and accuracy
    (skips untracked/ignored noise).  Falls back to a pruned ``os.walk``
    when git is unavailable or the directory is not a repo.

    *patterns* are passed verbatim as trailing arguments to ``git ls-files``
    (glob syntax, e.g. ``["*.py", "**/*.py"]``).
    """
    try:
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "--"] + patterns,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if res.returncode == 0 and res.stdout.strip():
            files = []
            for rel in res.stdout.splitlines():
                rel = rel.strip()
                if not rel:
                    continue
                abs_path = os.path.join(root, rel)
                # Skip if under a prune dir
                parts = rel.replace("\\", "/").split("/")
                if any(p in PRUNE_DIRS for p in parts):
                    continue
                files.append(abs_path)
            return files
    except Exception:
        pass

    # Fallback: os.walk
    suffix_set = set()
    plain_patterns = []
    for p in patterns:
        # crude: treat "*.ext" or "**/*.ext" as an extension filter
        basename = p.split("/")[-1]  # e.g. "**/*.py" → "*.py"
        if basename.startswith("*.") and basename.count(".") == 1:
            suffix_set.add(basename[1:])  # "*.py" → ".py"
        else:
            plain_patterns.append(p)

    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS]
        for fn in filenames:
            if suffix_set and not any(fn.endswith(s) for s in suffix_set):
                continue
            out.append(os.path.join(dirpath, fn))
    return out


# ---------------------------------------------------------------------------
# Standard gate runner
# ---------------------------------------------------------------------------

def run_gate(
    root: str,
    policy_name: str,
    scan_fn: Callable[[str], List[str]],
    report_mode: bool = False,
) -> None:
    """Execute the gate lifecycle and exit with an appropriate code.

    Parameters
    ----------
    root:
        Repo root directory to scan.
    policy_name:
        Base name of the policy file (e.g. ``"event-envelope"`` → reads
        ``governance/event-envelope-policy.json``).
    scan_fn:
        Callable that accepts ``root`` and returns a list of finding strings.
        Each string is both the human-readable message and the lookup key used
        against ``knownUnhandled``.
    report_mode:
        When True the gate always exits 0 regardless of findings or policy
        mode.  Findings are still printed so they appear in CI logs.
    """
    policy = load_policy(root, policy_name)
    findings: List[str] = scan_fn(root)

    if report_mode:
        if findings:
            print(f"[{policy_name}] REPORT — {len(findings)} finding(s):")
            for f in findings:
                print(f"  WARNING  {f}")
        else:
            print(f"[{policy_name}] REPORT — no findings.")
        sys.exit(0)

    if is_baseline_pending(policy):
        if findings:
            print(
                f"[{policy_name}] baseline-pending — {len(findings)} finding(s) "
                f"(warnings only, gate exits 0):"
            )
            for f in findings:
                print(f"  WARNING  {f}")
        else:
            print(f"[{policy_name}] baseline-pending — no findings.")
        sys.exit(0)

    # --- ratchet mode ---
    known: List[str] = policy.get("knownUnhandled", [])
    known_set = set(known)
    finding_set = set(findings)

    new_violations = [f for f in findings if f not in known_set]
    inherited = [f for f in findings if f in known_set]
    stale = [k for k in known if k not in finding_set]

    if inherited:
        print(f"[{policy_name}] ratchet — {len(inherited)} inherited (known) finding(s):")
        for f in inherited:
            print(f"  WARNING  {f}")

    if new_violations:
        print(f"[{policy_name}] ratchet — {len(new_violations)} NEW violation(s) (exit 1):")
        for f in new_violations:
            print(f"  ERROR    {f}")

    if stale:
        print(
            f"[{policy_name}] ratchet — {len(stale)} stale knownUnhandled entry(ies) "
            f"(resolved but not removed — exit 1):"
        )
        for s in stale:
            print(f"  STALE    {s}")

    if new_violations or stale:
        sys.exit(1)

    print(f"[{policy_name}] ratchet — OK (all findings are inherited or none).")
    sys.exit(0)
