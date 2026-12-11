"""Persist pytest report history in the existing Relate graph."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import relate

from .parser import stable_id
from .pytest_models import PytestExecutionResult, PytestReport, TestCaseRecord
from .relate_graph import (
    GraphIngestionError,
    _merge_node,
    _merge_relationship,
    _node_properties,
    _repository_id,
)
from .models import AnalysisResult, DefinitionRecord

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class PytestIngestionReport:
    repository_id: str
    run_id: str
    test_count: int
    result_count: int
    outcome_counts: dict[str, int]
    relationship_counts: dict[str, int]
    mapped_exercises_count: int


def _normalize_source_file(repository_path: Path, source_file: str | None) -> str | None:
    if not source_file:
        return None
    candidate = Path(source_file)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(repository_path.resolve()).as_posix()
        except ValueError:
            return candidate.as_posix()
    return candidate.as_posix().lstrip("./")


def _matching_function(
    case: TestCaseRecord,
    repository_path: Path,
    analysis: AnalysisResult | None,
) -> DefinitionRecord | None:
    if analysis is None or not case.test_function:
        return None
    source_file = _normalize_source_file(repository_path, case.source_file)
    if source_file is None:
        return None
    candidates = [
        definition
        for definition in analysis.definitions
        if definition.relative_path == source_file and definition.name == case.test_function
    ]
    if not candidates:
        return None
    class_name = (case.classname or "").replace("::", ".").split(".")[-1]
    class_candidates = [candidate for candidate in candidates if candidate.enclosing_class == class_name]
    if class_candidates:
        return sorted(class_candidates, key=lambda item: item.line)[0]
    top_level = [candidate for candidate in candidates if candidate.enclosing_class is None]
    return sorted(top_level or candidates, key=lambda item: item.line)[0]


def _test_run_id(repository_id: str, run_id: str) -> str:
    return stable_id("test_run", repository_id, run_id)


def ingest_pytest_report(
    connection: relate.Connection,
    report: PytestReport,
    repository_path: Path,
    analysis: AnalysisResult | None = None,
    repository_identifier: str | None = None,
    execution: PytestExecutionResult | None = None,
) -> PytestIngestionReport:
    """Persist a parsed pytest report in one explicit, idempotent transaction."""
    repository_id = _repository_id(repository_path, repository_identifier)
    run_node_id = _test_run_id(repository_id, report.run_id)
    outcome_counts = {"passed": report.passed, "failed": report.failed, "skipped": report.skipped, "error": report.errors}
    relationship_counts = {"INCLUDES": 0, "FOR_TEST": 0, "EXERCISES": 0}
    test_ids: set[str] = set()
    result_ids: set[str] = set()
    exercises_ids: set[str] = set()

    run_properties: dict[str, Any] = _node_properties(
        repository_id=repository_id,
        entity_type="TestRun",
        name=report.run_id,
        stable_id=run_node_id,
        run_id=report.run_id,
        run_timestamp_iso=report.run_timestamp_iso,
        source_report=report.source_report,
        total=report.total,
        passed=report.passed,
        failed=report.failed,
        skipped=report.skipped,
        errors=report.errors,
    )
    if execution is not None:
        run_properties.update(
            {
                "pytest_exit_code": execution.exit_code,
                "pytest_timed_out": execution.timed_out,
                "pytest_interrupted": execution.interrupted,
                "pytest_error": execution.error,
                "pytest_output": execution.output,
            }
        )

    try:
        connection.autocommit = False
        _merge_node(connection, "TestRun", run_properties)
        for case in report.test_cases:
            test_node_id = stable_id("test", repository_id, case.identity)
            result_node_id = stable_id("test_result", run_node_id, case.identity)
            test_ids.add(test_node_id)
            result_ids.add(result_node_id)
            _merge_node(
                connection,
                "Test",
                _node_properties(
                    repository_id=repository_id,
                    entity_type="Test",
                    name=case.identity,
                    stable_id=test_node_id,
                    identity=case.identity,
                    identity_source=case.identity_source,
                    suite_name=case.suite_name,
                    test_name=case.name,
                    classname=case.classname,
                    source_file=_normalize_source_file(repository_path, case.source_file),
                    test_function=case.test_function,
                ),
            )
            _merge_node(
                connection,
                "TestResult",
                _node_properties(
                    repository_id=repository_id,
                    entity_type="TestResult",
                    name=f"{report.run_id}:{case.identity}",
                    stable_id=result_node_id,
                    run_id=report.run_id,
                    test_identity=case.identity,
                    outcome=case.outcome,
                    duration_seconds=case.duration_seconds,
                    failure_message=case.failure_message,
                    traceback=case.traceback,
                ),
            )
            _merge_relationship(
                connection,
                "INCLUDES",
                run_node_id,
                result_node_id,
                stable_id("relationship", run_node_id, "INCLUDES", result_node_id),
                {"repository_id": repository_id, "relationship_type": "INCLUDES"},
            )
            relationship_counts["INCLUDES"] += 1
            _merge_relationship(
                connection,
                "FOR_TEST",
                result_node_id,
                test_node_id,
                stable_id("relationship", result_node_id, "FOR_TEST", test_node_id),
                {"repository_id": repository_id, "relationship_type": "FOR_TEST"},
            )
            relationship_counts["FOR_TEST"] += 1

            definition = _matching_function(case, repository_path, analysis)
            if definition is not None:
                relationship_id = stable_id("relationship", test_node_id, "EXERCISES", definition.id)
                exercises_ids.add(relationship_id)
                _merge_relationship(
                    connection,
                    "EXERCISES",
                    test_node_id,
                    definition.id,
                    relationship_id,
                    {
                        "repository_id": repository_id,
                        "relationship_type": "EXERCISES",
                        "mapping": "source_file_and_function",
                    },
                )
                relationship_counts["EXERCISES"] += 1
        connection.commit()
    except Exception as exc:
        try:
            connection.rollback()
        except Exception:
            LOGGER.exception("Failed to roll back pytest graph ingestion")
        raise GraphIngestionError(f"Failed to ingest pytest report: {exc}") from exc
    finally:
        connection.autocommit = True

    return PytestIngestionReport(
        repository_id=repository_id,
        run_id=report.run_id,
        test_count=len(test_ids),
        result_count=len(result_ids),
        outcome_counts=outcome_counts,
        relationship_counts=relationship_counts,
        mapped_exercises_count=len(exercises_ids),
    )

