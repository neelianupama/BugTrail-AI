"""CLI for extracting and ingesting Git history."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from ..graph import open_database
from .git import GitRepositoryAnalyzer
from .git_graph import ingest_git_history
from .parser import PythonRepositoryAnalyzer
from .relate_graph import ingest_analysis


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest Git history into BugTrail's Relate graph")
    parser.add_argument("repository", type=Path)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--database", type=Path, default=Path("data/bugtrail.rl"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    analysis = PythonRepositoryAnalyzer(args.repository).analyze()
    history = GitRepositoryAnalyzer(args.repository, args.limit).analyze()
    with open_database(args.database) as connection:
        if analysis.files or analysis.modules or analysis.definitions or analysis.imports or analysis.calls:
            ingest_analysis(connection, analysis, args.repository)
        report = ingest_git_history(connection, history, args.repository, analysis=analysis)

    print(f"Repository: {args.repository.resolve()}")
    print(f"Commits: {report.commit_count}")
    print(f"Changed files: {report.changed_file_count}")
    print(f"Nodes: {report.node_counts}")
    print(f"Relationships: {report.relationship_counts}")
    print(f"Warnings/errors: {len(report.errors)}")
    for error in report.errors:
        print(f"  - {error}")


if __name__ == "__main__":
    main()

