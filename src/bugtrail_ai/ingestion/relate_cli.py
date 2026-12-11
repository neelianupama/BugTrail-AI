"""CLI for ingesting a Python repository into the Relate graph store."""

from __future__ import annotations

import argparse
from pathlib import Path

from ..graph import open_database
from .parser import PythonRepositoryAnalyzer
from .relate_graph import ingest_analysis


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze and persist a Python repository in the Relate graph store")
    parser.add_argument("repository", type=Path, help="repository root to analyze and persist")
    parser.add_argument("--database", type=Path, default=Path("data/bugtrail.rl"), help="Relate database path")
    parser.add_argument("--identifier", help="optional stable repository identifier")
    args = parser.parse_args()

    analysis = PythonRepositoryAnalyzer(args.repository).analyze()
    with open_database(args.database) as connection:
        report = ingest_analysis(connection, analysis, args.repository, args.identifier)

    print(f"Repository: {args.repository.resolve()}")
    print(f"Repository ID: {report.repository_id}")
    print(f"Nodes: {report.node_counts}")
    print(f"Relationships: {report.relationship_counts}")
    if analysis.errors:
        print(f"Parse errors ({len(analysis.errors)}):")
        for error in analysis.errors:
            print(f"  - {error.relative_path}:{error.line}:{error.column} {error.message}")


if __name__ == "__main__":
    main()
