"""CLI for deterministic BugTrail graph investigations."""

from __future__ import annotations

import argparse
from pathlib import Path

from .investigation import InvestigationError, investigation_json, investigate_test, open_investigation_database


def main() -> None:
    parser = argparse.ArgumentParser(description="Investigate a failed pytest test from BugTrail's Relate graph")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--test-id", required=True, help="pytest node ID, stable Test ID, or stored test identity")
    parser.add_argument("--run-id", help="select a specific failed run")
    parser.add_argument("--depth", type=int, default=2, help="maximum CALLS traversal depth")
    parser.add_argument("--limit", type=int, default=100, help="maximum rows per evidence query")
    parser.add_argument("--database", type=Path, default=Path("data/bugtrail.rl"))
    parser.add_argument("--json", action="store_true", help="print deterministic JSON")
    args = parser.parse_args()

    try:
        with open_investigation_database(args.database) as connection:
            result = investigate_test(
                connection,
                args.repository,
                args.test_id,
                run_id=args.run_id,
                traversal_depth=args.depth,
                result_limit=args.limit,
            )
    except InvestigationError as exc:
        parser.error(str(exc))

    if args.json:
        print(investigation_json(result))
        return

    print(f"Investigation: {result.investigation_id}")
    print(f"Test: {result.target_test.get('identity') or result.target_test.get('name')}")
    print(f"Run: {result.selected_run['run_id']} ({result.selected_run['outcome']})")
    print(f"Failure: {result.failure_summary.get('message') or '(no message)'}")
    print(f"Code evidence: {len(result.code_dependencies)}")
    print(f"Related tests: {len(result.related_tests)}")
    print(f"Relevant commits: {len(result.relevant_commits)}")
    print(f"Historical failures: {len(result.historical_failures)}")
    print(f"Evidence paths: {len(result.evidence_paths)}")
    if result.unknowns:
        print("Unknowns:")
        for unknown in result.unknowns:
            print(f"  - {unknown}")
    if result.warnings:
        print("Warnings:")
        for warning in result.warnings:
            print(f"  - {warning}")


if __name__ == "__main__":
    main()

