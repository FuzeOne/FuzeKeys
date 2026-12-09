#!/usr/bin/env python3
from __future__ import annotations

import os
import re
import sys
from typing import List

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_gate_lib as lib

POLICY_PATH = os.path.join(REPO_ROOT, "governance", "idempotent-consumer-policy.json")

PY_CONSUMER_RES = [
    re.compile(r"AIOKafkaConsumer\s*\("),
    re.compile(r"KafkaConsumer\s*\("),
    re.compile(r"aiokafka\.AIOKafkaConsumer\s*\("),
]

TS_CONSUMER_RES = [
    re.compile(r"kafka\s*\.\s*consumer\s*\("),
    re.compile(r"new\s+(?:Kafka)?Consumer\s*\("),
    re.compile(r"consumer\s*\.\s*run\s*\("),
]


def scan_consumer_instantiations(root: str, runtime_paths: List[str]) -> List[str]:
    findings = []
    py_files = lib.candidate_files(root, ["*.py", "**/*.py"])
    ts_files = lib.candidate_files(root, ["*.ts", "**/*.ts", "*.js", "**/*.js"])

    def _is_runtime(rel: str) -> bool:
        return any(rel.startswith(rp) for rp in runtime_paths)

    for path in py_files:
        rel = os.path.relpath(path, root).replace("\\", "/")
        if _is_runtime(rel):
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
            for pattern in PY_CONSUMER_RES:
                if pattern.search(line):
                    findings.append(
                        f"{rel}:{lineno} — raw consumer instantiation: {line.strip()[:80]}"
                    )
                    break

    for path in ts_files:
        rel = os.path.relpath(path, root).replace("\\", "/")
        if _is_runtime(rel):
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
            for pattern in TS_CONSUMER_RES:
                if pattern.search(line):
                    findings.append(
                        f"{rel}:{lineno} — raw consumer instantiation: {line.strip()[:80]}"
                    )
                    break

    return findings


def main(argv: List[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    flags = {a for a in argv[1:] if a.startswith("--")}
    root = args[0] if args else REPO_ROOT
    report_only = "--report" in flags

    policy_path = os.path.join(root, "governance", "idempotent-consumer-policy.json")
    if not os.path.isfile(policy_path):
        policy_path = POLICY_PATH
    policy = lib.load_policy(policy_path)
    runtime_paths = list(policy.extra.get("runtimePaths", []))
    findings = scan_consumer_instantiations(root, runtime_paths)
    return lib.evaluate("gate-idempotent-consumer", findings, policy, report_only=report_only)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
