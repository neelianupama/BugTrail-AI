"""CLI for explicit pytest execution and JUnit report ingestion."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from ..graph import open_database
from .parser import PythonRepositoryAnalyzer
from .pytest_graph import ingest_pytest_report
from .pytest_report import JUnitReportError, parse_junit_report
from .pytest_runner import run_pytest
from .relate_graph import ingest_analysis


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest pytest results into BugTrail's Relate graph")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True, help="JUnit XML input or output path")
    parser.add_argument("--run-id", help="Stable identifier for this test run")
    parser.add_argument("--run", action="store_true", help="Explicitly execute pytest before ingesting the report")
    parser.add_argument("--timeout", type=float, default=300.0, help="pytest timeout in seconds")
    parser.add_argument("--database", type=Path, default=Path("data/bugtrail.rl"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    execution = run_pytest(args.repository, args.report, args.timeout) if args.run else None
    if execution is not None:
        print(f"Pytest exit code: {execution.exit_code}")
        print(f"Pytest timed out: {execution.timed_out}")
        if execution.error:
            print(f"Pytest execution warning: {execution.error}")
        if execution.output:
            print("Pytest output (redacted):")
            print(execution.output)

    try:
        report = parse_junit_report(args.report, run_id=args.run_id)
    except JUnitReportError as exc:
        parser.error(str(exc))

    analysis = PythonRepositoryAnalyzer(args.repository).analyze()
    with open_database(args.database) as connection:
        if analysis.files or analysis.modules or analysis.definitions or analysis.imports or analysis.calls:
            ingest_analysis(connection, analysis, args.repository)
        result = ingest_pytest_report(connection, report, args.repository, analysis=analysis, execution=execution)

    print(f"Run ID: {result.run_id}")
    print(f"Tests: {result.test_count}")
    print(f"Results: {result.result_count}")
    print(f"Outcomes: {result.outcome_counts}")
    print(f"Relationships: {result.relationship_counts}")
    print(f"EXERCISES mappings: {result.mapped_exercises_count}")


if __name__ == "__main__":
    main()

