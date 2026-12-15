#!/usr/bin/env python3
"""Shared library for the data-consistency event gates.

Standard: governance/data-consistency-standard.md §3, §4, §11.
Used by: gate_event_envelope.py, gate_outbox.py, gate_idempotent_consumer.py.
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Dict, List, Tuple

PRUNE_DIRS = {
    ".git", "node_modules", "dist", "build", ".venv", "venv",
    "vendor", "__pycache__", "coverage", ".next", ".terraform",
    ".turbo", ".cache", "out", "target", "storybook-static",
    "playwright-report", "test-results",
}


def load_policy(root: str, gate_name: str) -> Dict[str, Any]:
    """Load governance/<gate_name>-policy.json.

    When the file is absent the gate ships in baseline-pending mode — the most
    permissive posture — so a repo without a policy is never broken on first
    bootstrap.  Any deviation (stale entries, explicit ratchet) requires an
    explicit policy file.
    """
    path = os.path.join(root, "governance", f"{gate_name}-policy.json")
    if not os.path.isfile(path):
        return {"mode": "baseline-pending", "knownUnhandled": []}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def git_ls_py_files(root: str) -> List[str]:
    """Return all tracked Python files, pruning generated / vendored noise."""
    try:
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "--", "*.py"],
            capture_output=True, text=True, timeout=60,
        )
        if res.returncode == 0 and res.stdout.strip():
            return [
                os.path.join(root, p)
                for p in res.stdout.splitlines()
                if p.strip() and not any(
                    seg in PRUNE_DIRS
                    for seg in p.replace("\\", "/").split("/")
                )
            ]
    except Exception:  # noqa: BLE001
        pass
    out: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS]
        for fn in filenames:
            if fn.endswith(".py"):
                out.append(os.path.join(dirpath, fn))
    return out


def apply_policy(
    policy: Dict[str, Any],
    findings: List[Tuple[str, str]],
    gate_name: str,
    report_mode: bool = False,
) -> int:
    """Apply the policy to gate findings and emit GitHub Actions annotations.

    Returns 0 (pass) or 1 (fail).

    Modes
    -----
    baseline-pending
        Full scan; warn on all findings; suggest a baseline; exit 0.  This is
        the default for a freshly seeded repo — it gathers data without blocking.
    ratchet
        NEW violations fail immediately.  Inherited debt (knownUnhandled) warns
        and can only shrink.  Stale entries (now compliant but still listed) fail
        in BOTH modes — an allowlist that is not kept honest is not an allowlist.
    """
    mode = policy.get("mode", "baseline-pending")
    known: set = set(policy.get("knownUnhandled", []) or [])

    finding_keys = {k for k, _ in findings}
    new_violations = [(k, d) for k, d in findings if k not in known]
    inherited = [(k, d) for k, d in findings if k in known]
    stale = known - finding_keys

    if report_mode:
        print(f"=== {gate_name} report (mode: {mode}) ===")
        if not findings:
            print("  No findings.")
        else:
            for k, d in findings:
                tag = "[known]" if k in known else "[NEW]"
                print(f"  {tag} {d}")
        if stale:
            print("\n  Stale knownUnhandled entries (now compliant — remove them):")
            for s in sorted(stale):
                print(f"    - {s}")
        if findings:
            print(f"\nSuggested baseline for governance/{gate_name}-policy.json:")
            print(json.dumps({
                "mode": "ratchet",
                "knownUnhandled": sorted(finding_keys),
            }, indent=2))
        return 0

    # Stale entries always fail — an acknowledged-but-resolved entry that stays
    # listed is a lie; removing it is the only honest move.
    if stale:
        for entry in sorted(stale):
            print(
                f"::error title={gate_name}::knownUnhandled entry '{entry}' is now "
                f"compliant — remove it from governance/{gate_name}-policy.json to "
                "keep the allowlist honest."
            )
        return 1

    if mode == "baseline-pending":
        if findings:
            print(
                f"::warning title={gate_name}::baseline-pending — "
                f"{len(findings)} finding(s) (not yet enforced; commit a baseline "
                f"to governance/{gate_name}-policy.json and flip mode to 'ratchet' "
                "to enforce)"
            )
            for _, d in findings:
                print(f"  - {d}")
            print(f"\nSuggested governance/{gate_name}-policy.json:")
            print(json.dumps({
                "mode": "ratchet",
                "knownUnhandled": sorted(finding_keys),
            }, indent=2))
        else:
            print(f"{gate_name}: no findings (baseline-pending) — OK")
        return 0

    # ratchet
    if new_violations:
        print(
            f"::error title={gate_name}::{len(new_violations)} NEW violation(s) — "
            "fix them or add to knownUnhandled (with justification) in "
            f"governance/{gate_name}-policy.json."
        )
        for _, d in new_violations:
            print(f"  - {d}")
        return 1

    for _, d in inherited:
        print(f"::warning title={gate_name}::knownUnhandled (inherited debt): {d}")

    print(f"{gate_name}: OK ({len(inherited)} inherited, 0 new violations)")
    return 0
