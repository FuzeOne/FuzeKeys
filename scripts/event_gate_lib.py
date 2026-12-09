#!/usr/bin/env python3
"""Shared utilities for the event-system gate family.

Used by:
  - scripts/gate_event_envelope.py  (gate-event-envelope)
  - scripts/gate_outbox.py          (gate-outbox)
  - scripts/gate_idempotent_consumer.py (gate-idempotent-consumer)

No external dependencies — stdlib only.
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


def candidate_files(root: str, extensions: tuple[str, ...] | list[str]) -> list[str]:
    """Return tracked source files matching the given extensions.

    Prefers `git ls-files` for speed and to skip untracked/build noise.
    Falls back to a pruned os.walk when git is unavailable.
    """
    exts = tuple(extensions)
    try:
        args = ["git", "-C", root, "ls-files", "--"]
        for ext in exts:
            args.append(f"*{ext}")
            args.append(f"**/*{ext}")
        res = subprocess.run(args, capture_output=True, text=True, timeout=60)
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
            if any(fn.endswith(ext) for ext in exts):
                out.append(os.path.join(dirpath, fn))
    return out


def read_file(path: str) -> str:
    """Read file text, returning "" on OSError."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def lines_matching(text: str, pattern: str) -> list[tuple[int, str]]:
    """Return [(lineno, line), ...] for lines matching the regex pattern.

    lineno is 1-based.
    """
    rx = re.compile(pattern)
    result = []
    for i, line in enumerate(text.splitlines(), start=1):
        if rx.search(line):
            result.append((i, line))
    return result


def load_policy(policy_path: str) -> dict:
    """Load a JSON policy file; return {} if missing or unparseable."""
    if not os.path.isfile(policy_path):
        return {}
    try:
        with open(policy_path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}
