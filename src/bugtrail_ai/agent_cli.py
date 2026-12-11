"""CLI for evidence-grounded LLM investigations."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .agent import run_investigation_agent
from .investigation import InvestigationError, open_investigation_database


def main() -> None:
    parser = argparse.ArgumentParser(description="Run an evidence-grounded BugTrail AI investigation")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--test-id", required=True)
    parser.add_argument("--run-id")
    parser.add_argument("--depth", type=int, default=2)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--context-limit", type=int, default=50_000)
    parser.add_argument("--evidence-limit", type=int, default=300)
    parser.add_argument("--database", type=Path, default=Path("data/bugtrail.rl"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    try:
        with open_investigation_database(args.database) as connection:
            result = run_investigation_agent(
                connection,
                args.repository,
                args.test_id,
                run_id=args.run_id,
                traversal_depth=args.depth,
                result_limit=args.limit,
                max_context_chars=args.context_limit,
                max_evidence_items=args.evidence_limit,
            )
    except InvestigationError as exc:
        parser.error(str(exc))

    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return
    print(f"Status: {result.status}")
    print(f"Investigation: {result.graph_evidence['investigation_id']}")
    if result.report is None:
        print(f"AI analysis unavailable: {result.error}")
        print(f"Graph evidence preserved: {len(result.graph_evidence.get('code_dependencies', []))} code items")
        return
    print(f"Summary: {result.report.summary}")
    print("Verified facts:")
    for fact in result.report.verified_facts:
        print(f"  - {fact.fact} [{', '.join(fact.evidence_ids)}]")
    print("Root-cause hypotheses:")
    for hypothesis in result.report.root_cause_hypotheses:
        print(f"  - [{hypothesis.confidence}] {hypothesis.hypothesis}")
        print(f"    Evidence: {', '.join(hypothesis.supporting_evidence_ids) or '(none)'}")
    print("Diagnostic steps:")
    for step in result.report.recommended_diagnostic_steps:
        print(f"  - {step}")
    if result.report.missing_information:
        print("Missing information:")
        for item in result.report.missing_information:
            print(f"  - {item}")


if __name__ == "__main__":
    main()

