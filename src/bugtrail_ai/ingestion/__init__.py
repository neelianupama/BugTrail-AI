"""Deterministic Python repository ingestion for BugTrail AI."""

from .models import AnalysisResult
from .parser import PythonRepositoryAnalyzer
from .git import GitAnalyzerError, GitCommit, GitFileChange, GitHistory, GitRepositoryAnalyzer
from .git_graph import GitIngestionReport, ingest_git_history
from .pytest_graph import PytestIngestionReport, ingest_pytest_report
from .pytest_models import PytestExecutionResult, PytestReport, TestCaseRecord
from .pytest_report import JUnitReportError, parse_junit_report, redact_text
from .pytest_runner import run_pytest
from .relate_graph import (
    GraphIngestionError,
    GraphIngestionReport,
    calls_for_function,
    definitions_in_file,
    functions_in_module,
    imports_for_file,
    ingest_analysis,
    repository_summary,
)

__all__ = [
    "AnalysisResult",
    "GitAnalyzerError",
    "GitCommit",
    "GitFileChange",
    "GitHistory",
    "GitIngestionReport",
    "GitRepositoryAnalyzer",
    "JUnitReportError",
    "PytestExecutionResult",
    "PytestIngestionReport",
    "PytestReport",
    "TestCaseRecord",
    "GraphIngestionError",
    "GraphIngestionReport",
    "PythonRepositoryAnalyzer",
    "calls_for_function",
    "definitions_in_file",
    "functions_in_module",
    "imports_for_file",
    "ingest_analysis",
    "ingest_git_history",
    "ingest_pytest_report",
    "parse_junit_report",
    "redact_text",
    "run_pytest",
    "repository_summary",
]

