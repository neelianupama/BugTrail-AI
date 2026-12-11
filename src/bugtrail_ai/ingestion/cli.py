"""CLI for analyzing a Python repository."""

from __future__ import annotations

import argparse
from pathlib import Path

from .parser import PythonRepositoryAnalyzer


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze a Python repository for BugTrail AI")
    parser.add_argument("repository", type=Path, help="repository root to analyze")
    args = parser.parse_args()
    result = PythonRepositoryAnalyzer(args.repository).analyze()

    print(f"Repository: {args.repository.resolve()}")
    print(f"Files discovered ({len(result.files)}):")
    for record in result.files:
        print(f"  - {record.relative_path}")
    print(f"Functions and classes discovered ({len(result.definitions)}):")
    for record in result.definitions:
        print(f"  - {record.kind}: {record.relative_path}:{record.line} {record.qualified_name}")
    print(f"Imports discovered ({len(result.imports)}):")
    for record in result.imports:
        imported = record.imported_module
        if record.imported_name:
            imported += f".{record.imported_name}"
        print(f"  - {record.relative_path}:{record.line} {imported}")
    print(f"Function calls discovered ({len(result.calls)}):")
    for record in result.calls:
        scope = record.enclosing_function or record.enclosing_class or "module scope"
        print(f"  - {record.relative_path}:{record.line} {record.target} (in {scope})")
    print(f"Parse errors ({len(result.errors)}):")
    for error in result.errors:
        print(f"  - {error.relative_path}:{error.line}:{error.column} {error.message}")


if __name__ == "__main__":
    main()

