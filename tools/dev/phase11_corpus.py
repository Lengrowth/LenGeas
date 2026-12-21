"""Generate and verify the signed Phase 11 balance/exploit corpus report."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def generate(output: Path) -> int:
    from packages.simulation.corpus import (
        Ed25519CorpusSigner,
        build_corpus_report,
        corpus_summary,
    )

    report = build_corpus_report(signer=Ed25519CorpusSigner.generate())
    if not (
        report.baseline_ok
        and report.required_profiles_covered
        and report.required_metrics_covered
        and report.defects_caught
        and report.verify()
    ):
        print("FAIL corpus report failed coverage, assertions, or signature", file=sys.stderr)
        return 1
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(corpus_summary(report), indent=2, sort_keys=True))
    return 0


def verify(input_path: Path) -> int:
    from packages.simulation.corpus import verify_corpus_report

    document = json.loads(input_path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        print("FAIL corpus report is not an object", file=sys.stderr)
        return 1
    if not verify_corpus_report(document):
        print("FAIL corpus report digest or signature verification failed", file=sys.stderr)
        return 1
    if not (
        document.get("baseline_ok")
        and document.get("required_profiles_covered")
        and document.get("required_metrics_covered")
        and document.get("defects_caught")
        and document.get("signed")
    ):
        print("FAIL corpus report coverage or defect requirements are incomplete", file=sys.stderr)
        return 1
    print(
        "PASS corpus report verified: "
        f"{document.get('report_digest')} ({len(document.get('scenarios', []))} scenarios)"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    generate_parser = sub.add_parser("generate")
    generate_parser.add_argument(
        "--output",
        default="docs/evidence/phase-11/operations/corpus-report.json",
    )
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument(
        "--input",
        default="docs/evidence/phase-11/operations/corpus-report.json",
    )
    args = parser.parse_args()
    if args.command == "generate":
        return generate(ROOT / args.output)
    return verify(ROOT / args.input)


if __name__ == "__main__":
    raise SystemExit(main())
