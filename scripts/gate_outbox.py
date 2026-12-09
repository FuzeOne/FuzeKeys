#!/usr/bin/env python3
"""gate-outbox — no direct Kafka producer calls outside the transactional-outbox relay.

Scans Python source files for direct Kafka producer instantiation patterns:
  - AIOKafkaProducer(
  - KafkaProducer(
  - confluent_kafka.Producer(

Files under `allowedProducerPaths` in the policy are exempt (they ARE the relay).
Files listed under `ratchet.knownFailing` paths are counted but not fatal.

Policy: governance/outbox-policy.json (or --policy path).

Usage:
  python scripts/gate_outbox.py           # enforcing — exit 1 on violations
  python scripts/gate_outbox.py --report  # report only — always exit 0
  python scripts/gate_outbox.py --root /path/to/repo
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_gate_lib import candidate_files, load_policy, lines_matching, read_file  # noqa: E402

DEFAULT_POLICY_PATH = "governance/outbox-policy.json"

# Direct producer instantiation patterns
_PRODUCER_PATTERNS = [
    r"AIOKafkaProducer\s*\(",
    r"\bKafkaProducer\s*\(",
    r"confluent_kafka\.Producer\s*\(",
]

# Combined pattern
_PRODUCER_RE = "|".join(_PRODUCER_PATTERNS)


def _is_under(path: str, allowed_paths: list[str], root: str) -> bool:
    """Return True if path falls under any of the allowed path prefixes."""
    rel = os.path.relpath(path, root).replace("\\", "/")
    for allowed in allowed_paths:
        allowed_norm = allowed.rstrip("/")
        if rel == allowed_norm or rel.startswith(allowed_norm + "/"):
            return True
    return False


def scan(root: str, policy: dict) -> list[tuple[str, int, str, bool]]:
    """Scan for violations. Returns [(relpath, lineno, line, is_ratcheted), ...]."""
    allowed = [str(p) for p in (policy.get("allowedProducerPaths") or [])]
    ratchet_paths = list((policy.get("ratchet") or {}).get("knownFailing") or {})

    findings = []
    for path in candidate_files(root, [".py"]):
        if _is_under(path, allowed, root):
            continue
        text = read_file(path)
        if not text:
            continue
        matches = lines_matching(text, _PRODUCER_RE)
        if not matches:
            continue
        rel = os.path.relpath(path, root).replace("\\", "/")
        ratcheted = _is_under(path, ratchet_paths, root)
        for lineno, line in matches:
            findings.append((rel, lineno, line.strip(), ratcheted))
    return findings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="repo root (default: .)")
    ap.add_argument(
        "--policy",
        default=None,
        help=f"policy file path (default: <root>/{DEFAULT_POLICY_PATH})",
    )
    ap.add_argument(
        "--report",
        action="store_true",
        help="print findings and always exit 0 (report-only mode)",
    )
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    policy_path = args.policy or os.path.join(root, DEFAULT_POLICY_PATH)
    policy = load_policy(policy_path)

    findings = scan(root, policy)

    if not findings:
        print("gate-outbox: OK — no direct Kafka producer calls found outside allowed paths.")
        return 0

    fatal = [f for f in findings if not f[3]]
    ratcheted = [f for f in findings if f[3]]

    for rel, lineno, line, is_ratcheted in findings:
        prefix = "::warning::" if (args.report or is_ratcheted) else "::error::"
        print(f"{prefix}gate-outbox: {rel}:{lineno}: {line}")

    if ratcheted:
        print(
            f"\ngate-outbox: {len(ratcheted)} ratcheted finding(s) — DEBT, not a setting. "
            "Remove from ratchet.knownFailing once fixed."
        )

    if not fatal:
        print("gate-outbox: no fatal findings — all violations are ratcheted.")
        return 0

    if args.report:
        print(
            f"\ngate-outbox: {len(findings)} finding(s), {len(fatal)} non-ratcheted "
            "(report mode — not enforcing)"
        )
        return 0

    print(
        f"\ngate-outbox: FAILED — {len(fatal)} direct Kafka producer call(s) outside "
        "the transactional-outbox relay."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
