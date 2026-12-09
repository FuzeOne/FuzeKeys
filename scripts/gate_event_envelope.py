#!/usr/bin/env python3
"""gate-event-envelope — every registered topic's schema is on envelope v2.

Envelope v2 requires: eventId, aggregateId, aggregateType, aggregateVersion.

Scans the TypeScript event registry (contracts/events/, frontend/src/events/,
or any *.events.ts / event-registry* file) and JSON schema files. Reports
topics whose schema lacks the required v2 envelope fields.

Policy: governance/event-envelope-policy.json
  mode: "baseline-pending" | "ratchet"
  knownUnhandled: ["contracts/events/foo.ts:FooEvent"]
  registryPaths: ["contracts/events/"]  # optional override
"""
from __future__ import annotations
import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(__file__))
import event_gate_lib as lib

GATE_NAME = "gate-event-envelope"

# Envelope v2 required fields
ENVELOPE_V2_FIELDS = {"eventId", "aggregateId", "aggregateType", "aggregateVersion"}

# Patterns that mark a TypeScript file as an event schema definition
TS_ENVELOPE_FIELD_RE = re.compile(
    r"\b(eventId|aggregateId|aggregateType|aggregateVersion)\s*[?:]", re.M
)
TS_EVENT_TYPE_RE = re.compile(
    r"\b(?:interface|type)\s+(\w+Event\w*)\s*(?:=\s*\{|\{)", re.M
)
TS_MISSING_FIELD_RE = re.compile(
    r"\b(?:interface|type)\s+(\w+Event\w*)\s*(?:=\s*\{|\{)",
)
JSON_SCHEMA_EVENT_RE = re.compile(r'"type"\s*:\s*"object"')

PRUNE_DIRS = lib.PRUNE_DIRS


def _tracked_files(root: str, extensions: list[str]) -> list[str]:
    try:
        patterns = [f"*.{e}" for e in extensions]
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "--"] + patterns,
            capture_output=True, text=True, timeout=60,
        )
        if res.returncode == 0 and res.stdout.strip():
            return [
                os.path.join(root, p)
                for p in res.stdout.splitlines()
                if p.strip()
                and not any(seg in PRUNE_DIRS for seg in p.replace("\\", "/").split("/"))
            ]
    except Exception:
        pass
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE_DIRS]
        for fn in filenames:
            if any(fn.endswith(f".{e}") for e in extensions):
                out.append(os.path.join(dirpath, fn))
    return sorted(out)


def _is_event_registry_file(path: str) -> bool:
    """Heuristic: file is an event registry / event schema definition."""
    base = os.path.basename(path).lower()
    if re.search(r"event[s\-_]?(registry|schema|types|topics|definitions|contracts)?", base):
        return True
    parent = os.path.dirname(path).replace("\\", "/")
    if re.search(r"/(events?|topics?|contracts?)/", parent + "/"):
        return True
    return False


def find_ts_violations(root: str, policy: dict) -> list[str]:
    """Find TypeScript event type definitions lacking envelope v2 fields."""
    registry_paths = policy.get("registryPaths", []) or []
    violations = []

    for path in _tracked_files(root, ["ts", "tsx"]):
        rel = os.path.relpath(path, root).replace("\\", "/")

        # Restrict to event registry files unless overridden
        if registry_paths:
            if not any(rel.startswith(rp.rstrip("/")) for rp in registry_paths):
                continue
        elif not _is_event_registry_file(path):
            continue

        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
        except OSError:
            continue

        for match in TS_MISSING_FIELD_RE.finditer(text):
            type_name = match.group(1)
            # The regex ends with '{', so the opening brace is match.end()-1
            body_start = match.end() - 1
            if body_start < 0 or text[body_start] != "{":
                # Fallback: scan forward for '{'
                body_start = text.find("{", match.end())
            if body_start == -1:
                continue
            depth = 0
            body_end = body_start
            for i in range(body_start, min(body_start + 2000, len(text))):
                if text[i] == "{":
                    depth += 1
                elif text[i] == "}":
                    depth -= 1
                    if depth == 0:
                        body_end = i
                        break
            body = text[body_start:body_end + 1]

            # Check if all envelope v2 fields are present
            missing = [
                f for f in sorted(ENVELOPE_V2_FIELDS)
                if not re.search(rf"\b{f}\b", body)
            ]
            if missing:
                lineno = text[:match.start()].count("\n") + 1
                violations.append(
                    f"{rel}:{lineno}:{type_name} missing envelope v2 field(s): "
                    f"{', '.join(missing)}"
                )

    return violations


def find_json_violations(root: str, policy: dict) -> list[str]:
    """Find JSON schema event definitions lacking envelope v2 fields."""
    violations = []
    for path in _tracked_files(root, ["json"]):
        rel = os.path.relpath(path, root).replace("\\", "/")
        if not _is_event_registry_file(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
            schema = json.loads(text)
        except Exception:
            continue
        if not isinstance(schema, dict):
            continue
        props = schema.get("properties", {}) or {}
        if not props:
            continue
        missing = [f for f in sorted(ENVELOPE_V2_FIELDS) if f not in props]
        if missing:
            violations.append(
                f"{rel}: schema missing envelope v2 field(s): {', '.join(missing)}"
            )
    return violations


def find_violations(root: str, policy: dict) -> list[str]:
    return find_ts_violations(root, policy) + find_json_violations(root, policy)


def main() -> int:
    parser = argparse.ArgumentParser(description=GATE_NAME)
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()

    root = args.root
    policy = lib.load_policy(root, "event-envelope")
    findings = find_violations(root, policy)

    if args.report:
        if findings:
            print(f"{GATE_NAME} report: {len(findings)} non-v2 event schema(s):")
            for f in findings:
                print(f"  {f}")
            print("\nSuggested knownUnhandled entries:")
            for f in findings:
                entry = f.split(":")[0] + ":" + f.split(":")[1] if ":" in f else f
                print(f'  "{entry}"')
        else:
            print(f"{GATE_NAME} report: no event schemas found, or all on envelope v2 (clean)")
        return 0

    return lib.apply_ratchet(findings, policy, GATE_NAME)


if __name__ == "__main__":
    sys.exit(main())
