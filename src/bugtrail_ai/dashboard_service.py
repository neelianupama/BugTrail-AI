"""Streamlit-independent orchestration and export helpers for the dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .agent import run_investigation_agent
from .agent_models import AgentRunResult
from .graph import open_database
from .ingestion.git import GitHistory, GitRepositoryAnalyzer
from .ingestion.git_graph import GitIngestionReport, ingest_git_history
from .ingestion.models import AnalysisResult
from .ingestion.parser import PythonRepositoryAnalyzer, stable_id
from .ingestion.pytest_graph import PytestIngestionReport, ingest_pytest_report
from .ingestion.pytest_models import PytestExecutionResult, PytestReport
from .ingestion.pytest_report import parse_junit_report
from .ingestion.pytest_runner import run_pytest
from .ingestion.relate_graph import GraphIngestionReport, ingest_analysis
from .investigation import investigate_test, open_investigation_database
from .investigation_models import InvestigationResult


@dataclass(frozen=True)
class RepositoryIngestionResult:
    analysis: AnalysisResult
    graph: GraphIngestionReport


@dataclass(frozen=True)
class GitDashboardResult:
    history: GitHistory
    graph: GitIngestionReport


@dataclass(frozen=True)
class PytestDashboardResult:
    report: PytestReport | None
    ingestion: PytestIngestionReport | None
    execution: PytestExecutionResult | None
    ingestion_error: str | None = None


def repository_id(repository_path: Path) -> str:
    return stable_id("repository", repository_path.resolve().as_posix())


def ingest_repository(repository_path: Path, database_path: Path) -> RepositoryIngestionResult:
    analysis = PythonRepositoryAnalyzer(repository_path).analyze()
    with open_database(database_path) as connection:
        graph = ingest_analysis(connection, analysis, repository_path)
    return RepositoryIngestionResult(analysis, graph)


def ingest_git(repository_path: Path, database_path: Path, limit: int) -> GitDashboardResult:
    analysis = PythonRepositoryAnalyzer(repository_path).analyze()
    history = GitRepositoryAnalyzer(repository_path, history_limit=limit).analyze()
    with open_database(database_path) as connection:
        ingest_analysis(connection, analysis, repository_path)
        graph = ingest_git_history(connection, history, repository_path, analysis=analysis)
    return GitDashboardResult(history, graph)


def ingest_report(repository_path: Path, database_path: Path, report_path: Path, run_id: str | None = None) -> PytestDashboardResult:
    analysis = PythonRepositoryAnalyzer(repository_path).analyze()
    full_analysis = PythonRepositoryAnalyzer(repository_path, ignored_directories=[]).analyze()
    report = parse_junit_report(report_path, run_id=run_id)
    with open_database(database_path) as connection:
        ingest_analysis(connection, analysis, repository_path)
        ingest_analysis(connection, full_analysis, repository_path)
        ingestion = ingest_pytest_report(connection, report, repository_path, analysis=full_analysis)
    return PytestDashboardResult(report, ingestion, None)


def execute_and_ingest_pytest(
    repository_path: Path,
    database_path: Path,
    report_path: Path,
    timeout_seconds: float,
    run_id: str | None = None,
) -> PytestDashboardResult:
    execution = run_pytest(repository_path, report_path, timeout_seconds)
    if not report_path.exists():
        return PytestDashboardResult(None, None, execution, execution.error)
    try:
        analysis = PythonRepositoryAnalyzer(repository_path).analyze()
        full_analysis = PythonRepositoryAnalyzer(repository_path, ignored_directories=[]).analyze()
        report = parse_junit_report(report_path, run_id=run_id)
        with open_database(database_path) as connection:
            ingest_analysis(connection, analysis, repository_path)
            ingest_analysis(connection, full_analysis, repository_path)
            ingestion = ingest_pytest_report(connection, report, repository_path, analysis=full_analysis, execution=execution)
        return PytestDashboardResult(report, ingestion, execution)
    except Exception:
        return PytestDashboardResult(None, None, execution, "JUnit report ingestion failed; inspect the report and retry.")


def _read_rows(connection: Any, query: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [row.data() for row in connection.execute(query, params).fetchall()]


def repository_overview(database_path: Path, repository_path: Path) -> dict[str, Any]:
    repo_id = repository_id(repository_path)
    with open_investigation_database(database_path) as connection:
        rows = _read_rows(
            connection,
            """
            MATCH (node)
            WHERE node.repository_id = $repository_id
            RETURN node.entity_type AS entity_type, count(*) AS count
            ORDER BY entity_type
            """,
            {"repository_id": repo_id},
        )
    return {row["entity_type"]: row["count"] for row in rows}


def failed_tests(database_path: Path, repository_path: Path, limit: int = 100) -> list[dict[str, Any]]:
    repo_id = repository_id(repository_path)
    with open_investigation_database(database_path) as connection:
        return _read_rows(
            connection,
            """
            MATCH (run:TestRun)-[:INCLUDES]->(result:TestResult)-[:FOR_TEST]->(test:Test)
            WHERE run.repository_id = $repository_id AND result.outcome IN ['failed', 'error']
            RETURN DISTINCT test.stable_id AS test_id,
                   test.identity AS identity,
                   test.source_file AS source_file,
                   test.test_function AS test_function,
                   result.outcome AS outcome,
                   run.run_id AS run_id,
                   run.run_timestamp_iso AS run_timestamp_iso,
                   result.failure_message AS failure_message
            ORDER BY run.run_timestamp_iso DESC, test.identity
            LIMIT $limit
            """,
            {"repository_id": repo_id, "limit": limit},
        )


def test_runs(database_path: Path, repository_path: Path, test_id: str, limit: int = 100) -> list[dict[str, Any]]:
    repo_id = repository_id(repository_path)
    with open_investigation_database(database_path) as connection:
        return _read_rows(
            connection,
            """
            MATCH (run:TestRun)-[:INCLUDES]->(result:TestResult)-[:FOR_TEST]->(test:Test {stable_id: $test_id})
            WHERE run.repository_id = $repository_id
            RETURN run.run_id AS run_id, run.run_timestamp_iso AS run_timestamp_iso,
                   result.outcome AS outcome, result.stable_id AS result_id
            ORDER BY run.run_timestamp_iso DESC, run.run_id DESC
            LIMIT $limit
            """,
            {"repository_id": repo_id, "test_id": test_id, "limit": limit},
        )


def investigate(database_path: Path, repository_path: Path, test_id: str, run_id: str | None, depth: int, limit: int) -> InvestigationResult:
    with open_investigation_database(database_path) as connection:
        return investigate_test(connection, repository_path, test_id, run_id, depth, limit)


def analyze_with_ai(
    database_path: Path,
    repository_path: Path,
    test_id: str,
    run_id: str | None,
    depth: int,
    limit: int,
    context_limit: int,
    evidence_limit: int,
) -> AgentRunResult:
    from .investigation import open_investigation_database

    with open_investigation_database(database_path) as connection:
        return run_investigation_agent(
            connection,
            repository_path,
            test_id,
            run_id=run_id,
            traversal_depth=depth,
            result_limit=limit,
            max_context_chars=context_limit,
            max_evidence_items=evidence_limit,
        )


def investigation_markdown(result: InvestigationResult, ai_result: AgentRunResult | None = None) -> str:
    lines = [
        "# BugTrail AI Investigation",
        "",
        f"- Investigation ID: `{result.investigation_id}`",
        f"- Test: `{result.target_test.get('identity') or result.target_test.get('name')}`",
        f"- Run: `{result.selected_run.get('run_id')}`",
        f"- Outcome: `{result.selected_run.get('outcome')}`",
        "",
        "## Verified graph facts",
    ]
    for item in result.direct_facts + result.code_dependencies + result.relevant_commits + result.historical_failures:
        lines.append(f"- **{item.evidence_type}** `{item.evidence_id}`: {item.description}")
    lines += ["", "## AI analysis"]
    if ai_result is None or ai_result.report is None:
        lines.append(f"AI analysis unavailable: {ai_result.error if ai_result else 'not requested'}")
    else:
        report = ai_result.report
        lines += [f"### Summary\n{report.summary}", "", "### Verified facts"]
        lines.extend(f"- {fact.fact} _(evidence: {', '.join(fact.evidence_ids)})_" for fact in report.verified_facts)
        lines += ["", "### Root-cause hypotheses"]
        for hypothesis in report.root_cause_hypotheses:
            lines.append(f"- **{hypothesis.confidence}** {hypothesis.hypothesis}")
            lines.append(f"  - Reasoning: {hypothesis.reasoning}")
            lines.append(f"  - Supporting evidence: {', '.join(hypothesis.supporting_evidence_ids) or 'none'}")
            lines.append(f"  - Contradicting evidence: {', '.join(hypothesis.contradicting_evidence_ids) or 'none'}")
        lines += ["", "### Diagnostic steps"]
        lines.extend(f"- {step}" for step in report.recommended_diagnostic_steps)
        lines += ["", "### Limitations"]
        lines.extend(f"- {limitation}" for limitation in report.limitations)
    return "\n".join(lines) + "\n"

