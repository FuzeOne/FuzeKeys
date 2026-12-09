#!/usr/bin/env python3
from __future__ import annotations

import os
import re
import sys
from typing import List

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib

POLICY_PATH = os.path.join(REPO_ROOT, "governance", "outbox-policy.json")

TEST_DIR_RE = re.compile(r"(^|/)(__tests__|tests?|test_|_test|\.test\.|\.spec\.)", re.I)

PY_PRODUCER_RES = [
    re.compile(r"KafkaProducer\s*\("),
    re.compile(r"AIOKafkaProducer\s*\("),
    re.compile(r"(?:producer|_producer)\s*\.\s*(?:produce|send|publish)\s*\("),
]

TS_PRODUCER_RES = [
    re.compile(r"new\s+(?:Kafka)?Producer\s*\("),
    re.compile(r"kafkaProducer\s*\.\s*send\s*\("),
]


def _is_test_path(rel: str) -> bool:
    return bool(TEST_DIR_RE.search("/" + rel))


def scan_producer_calls(root: str, relay_paths: List[str]) -> List[str]:
    findings = []
    py_files = lib.candidate_files(root, ["*.py", "**/*.py"])
    ts_files = lib.candidate_files(root, ["*.ts", "**/*.ts", "*.js", "**/*.js"])

    def _is_relay(rel: str) -> bool:
        return any(rel.startswith(rp) for rp in relay_paths)

    for path in py_files:
        rel = os.path.relpath(path, root).replace("\\", "/")
        if _is_test_path(rel) or _is_relay(rel):
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            for pattern in PY_PRODUCER_RES:
                if pattern.search(line):
                    findings.append(f"{rel}:{lineno} — direct producer call: {line.strip()[:80]}")
                    break

    for path in ts_files:
        rel = os.path.relpath(path, root).replace("\\", "/")
        if _is_test_path(rel) or _is_relay(rel):
            continue
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            stripped = line.lstrip()
            if stripped.startswith("//"):
                continue
            for pattern in TS_PRODUCER_RES:
                if pattern.search(line):
                    findings.append(f"{rel}:{lineno} — direct producer call: {line.strip()[:80]}")
                    break

    return findings


def main(argv: List[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    flags = {a for a in argv[1:] if a.startswith("--")}
    root = args[0] if args else REPO_ROOT
    report_only = "--report" in flags

    policy_path = os.path.join(root, "governance", "outbox-policy.json")
    if not os.path.isfile(policy_path):
        policy_path = POLICY_PATH
    policy = lib.load_policy(policy_path)
    relay_paths = list(policy.extra.get("outboxRelayPaths", []))
    findings = scan_producer_calls(root, relay_paths)
    return lib.evaluate("gate-outbox", findings, policy, report_only=report_only)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
