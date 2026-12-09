#!/usr/bin/env python3
"""Shared library for data-consistency event gates.

Provides policy loading, file discovery, and mode helpers used by
gate_event_envelope, gate_outbox, and gate_idempotent_consumer.

Policy schema (governance/<gate>-policy.json):
  {
    "mode": "baseline-pending" | "ratchet",
    "runtimePaths": ["path/to/runtime/..."],   # optional — exempt from consumer/outbox checks
    "topicRegistryPath": "src/events/topics",   # optional — for envelope gate
    "knownUnhandled": ["file.py:line", ...]     # shrink-only list of accepted debt
  }

baseline-pending  full scan, warn, exit 0 always (until repo is baselined)
ratchet           new violations (not in knownUnhandled) -> exit 1; listed entries warn only;
                  an entry that is now compliant FAILS (encourages cleanup)
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Dict, List


PRUNE_DIRS = {
    ".git", "node_modules", "dist", "build", ".venv", "venv", "vendor",
    "__pycache__", "coverage", ".next", ".terraform", ".turbo", ".cache",
    "out", "target", "storybook-static", "playwright-report", "test-results",
    "modules",
}


def load_policy(root: str, policy_filename: str) -> Dict[str, Any]:
    """Load a per-repo policy file. Missing file -> baseline-pending defaults."""
    path = os.path.join(root, "governance", policy_filename)
    if not os.path.exists(path):
        return {"mode": "baseline-pending", "knownUnhandled": [], "runtimePaths": []}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("mode", "baseline-pending")
    data.setdefault("knownUnhandled", [])
    data.setdefault("runtimePaths", [])
    return data


def ls_files(root: str, *extensions: str) -> List[str]:
    """Return tracked source files with the given extensions (e.g. 'py', 'ts').

    Uses ``git ls-files`` for speed/accuracy; falls back to ``os.walk`` if the
    directory is not a git repo or git is unavailable.
    """
    patterns = [f"*.{ext}" for ext in extensions]
    try:
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "--"] + patterns,
            capture_output=True, text=True, timeout=60,
        )
        if res.returncode == 0 and res.stdout.strip():
            return [
                os.path.join(root, p)
                for p in res.stdout.splitlines()
                if p.strip()
                and not any(
                    seg in PRUNE_DIRS
                    for seg in p.replace("\\", "/").split("/")
                )
            ]
    except Exception:
        pass
    # Fallback: os.walk
    out: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS]
        for fn in filenames:
            if any(fn.endswith(f".{ext}") for ext in extensions):
                out.append(os.path.join(dirpath, fn))
    return out


def is_ratchet(policy: Dict[str, Any]) -> bool:
    return policy.get("mode") == "ratchet"


def get_known_unhandled(policy: Dict[str, Any]) -> List[str]:
    return list(policy.get("knownUnhandled", []))


def get_runtime_paths(policy: Dict[str, Any], root: str) -> List[str]:
    """Return absolute paths that are the runtime implementation (exempt from checks)."""
    return [
        os.path.normpath(os.path.join(root, p))
        for p in policy.get("runtimePaths", [])
    ]


def rel(root: str, path: str) -> str:
    """Return path relative to root (for compact reporting)."""
    try:
        return os.path.relpath(path, root)
    except ValueError:
        return path
