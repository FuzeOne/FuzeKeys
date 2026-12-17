#!/usr/bin/env python3
"""Shared helpers for the data-consistency event gates.

Used by:
  gate_event_envelope.py
  gate_outbox.py
  gate_idempotent_consumer.py
"""

import json
import os
import subprocess
from typing import Any, Dict, Iterable, Optional, Tuple

SKIP_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        "dist",
        "build",
        ".venv",
        "venv",
        "__pycache__",
        "coverage",
        ".next",
        ".terraform",
        ".turbo",
        ".cache",
        "out",
        "target",
    }
)


def rel(path: str, root: str) -> str:
    """Return a POSIX-style path relative to *root* (no backslashes)."""
    try:
        r = os.path.relpath(path, root)
    except ValueError:
        # On Windows relpath can fail across drives; fall back to abs path.
        r = path
    return r.replace("\\", "/")


def git_tracked_files(root: str, *extensions: str) -> Iterable[str]:
    """Yield absolute paths of tracked source files matching *extensions*.

    Falls back to os.walk when git is unavailable or *root* is not a git repo.
    *extensions* should be like ``".py"``, ``".ts"`` etc.  An empty list means
    all files are considered (use with care).
    """
    exts = tuple(extensions)

    def _matches(name: str) -> bool:
        return (not exts) or any(name.endswith(e) for e in exts)

    # Try git ls-files first (respects .gitignore, only tracked files).
    try:
        result = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            text=True,
            cwd=root,
            timeout=30,
        )
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                line = line.strip()
                if not line:
                    continue
                abs_path = os.path.join(root, line)
                if _matches(abs_path) and os.path.isfile(abs_path):
                    # Skip paths inside SKIP_DIRS.
                    parts = set(line.replace("\\", "/").split("/"))
                    if parts.isdisjoint(SKIP_DIRS):
                        yield abs_path
            return
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    # Fallback: walk the directory tree.
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune skipped directories in-place.
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in filenames:
            if _matches(fname):
                yield os.path.join(dirpath, fname)


def load_policy(
    path: str, default: Dict[str, Any]
) -> Tuple[Dict[str, Any], Optional[str]]:
    """Load a JSON policy file, merging it over *default*.

    Returns ``(policy, source)`` where *source* is the absolute path of the
    loaded file, ``None`` when the file was absent, or ``"<error>"`` when the
    file exists but could not be parsed.
    """
    if not os.path.isfile(path):
        return dict(default), None

    try:
        with open(path, encoding="utf-8") as fh:
            on_disk = json.load(fh)
        merged = {**default, **on_disk}
        return merged, os.path.abspath(path)
    except Exception:  # noqa: BLE001
        return dict(default), "<error>"


def is_enforcing(policy: Dict[str, Any]) -> bool:
    """Return True when the policy is in ratchet (enforcing) mode.

    Any value other than ``"baseline-pending"`` is treated as ratchet.
    """
    return policy.get("mode", "ratchet") != "baseline-pending"
