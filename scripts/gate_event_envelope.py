#!/usr/bin/env python3
from __future__ import annotations

import os
import re
import sys
from typing import List

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib

POLICY_PATH = os.path.join(REPO_ROOT, "governance", "event-envelope-policy.json")

V2_FIELDS = {
    "event_id",
    "event_type",
    "schema_version",
    "aggregate_type",
    "aggregate_id",
    "aggregate_version",
    "occurred_at",
    "payload",
}

CLASS_RE = re.compile(r"^class\s+(\w+)\s*[\(:]", re.M)
FIELD_RE = re.compile(r"^\s{4}(\w+)\s*[=:]", re.M)


def _is_envelope_candidate(class_name: str, body: str) -> bool:
    if "envelope" in class_name.lower():
        return True
    fields_in_body = set(FIELD_RE.findall(body))
    return "schema_version" in fields_in_body


def _extract_classes(text: str):
    matches = list(CLASS_RE.finditer(text))
    result = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end]
        result.append((m.group(1), body))
    return result


def scan_envelopes(root: str) -> List[str]:
    findings = []
    files = lib.candidate_files(root, ["*.py", "**/*.py"])
    for path in files:
        rel = os.path.relpath(path, root).replace("\\", "/")
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                text = f.read()
        except OSError:
            continue
        for class_name, body in _extract_classes(text):
            if not _is_envelope_candidate(class_name, body):
                continue
            fields_in_class = set(FIELD_RE.findall(body))
            missing = V2_FIELDS - fields_in_class
            if missing:
                findings.append(
                    f"{rel}: class {class_name} is an envelope candidate but missing "
                    f"v2 field(s): {', '.join(sorted(missing))}"
                )
    return findings


def main(argv: List[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    flags = {a for a in argv[1:] if a.startswith("--")}
    root = args[0] if args else REPO_ROOT
    report_only = "--report" in flags

    policy_path = os.path.join(root, "governance", "event-envelope-policy.json")
    if not os.path.isfile(policy_path):
        policy_path = POLICY_PATH
    policy = lib.load_policy(policy_path)
    findings = scan_envelopes(root)
    return lib.evaluate("gate-event-envelope", findings, policy, report_only=report_only)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
