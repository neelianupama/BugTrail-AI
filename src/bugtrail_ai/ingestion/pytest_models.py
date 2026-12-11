"""Typed models for pytest execution and JUnit XML ingestion."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TestCaseRecord:
    identity: str
    identity_source: str
    suite_name: str
    name: str
    classname: str | None
    source_file: str | None
    test_function: str | None
    outcome: str
    duration_seconds: float | None
    failure_message: str | None
    traceback: str | None


@dataclass(frozen=True)
class PytestReport:
    run_id: str
    run_timestamp_iso: str
    source_report: str
    test_cases: tuple[TestCaseRecord, ...]
    total: int
    passed: int
    failed: int
    skipped: int
    errors: int


@dataclass(frozen=True)
class PytestExecutionResult:
    report_path: str
    exit_code: int | None
    timed_out: bool
    interrupted: bool
    output: str
    error: str | None

