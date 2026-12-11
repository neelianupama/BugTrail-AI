"""Pytest JUnit parsing, execution handling, and Relate persistence tests."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.bugtrail_ai.graph import create_sample_graph, open_database, retrieve_sample_relationship
from src.bugtrail_ai.ingestion import (
    GitRepositoryAnalyzer,
    JUnitReportError,
    PythonRepositoryAnalyzer,
    ingest_analysis,
    ingest_git_history,
    ingest_pytest_report,
    parse_junit_report,
    run_pytest,
)


REPORT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="payments" tests="5">
    <testcase classname="tests.test_sample" name="test_pass" file="tests/test_sample.py" time="0.01">
      <properties><property name="nodeid" value="tests/test_sample.py::test_pass" /></properties>
    </testcase>
    <testcase classname="tests.test_sample" name="test_fail" file="tests/test_sample.py" time="0.02">
      <properties><property name="nodeid" value="tests/test_sample.py::test_fail" /></properties>
      <failure message="token=super-secret">AssertionError: password=my-password</failure>
    </testcase>
    <testcase classname="tests.test_sample" name="test_skip" file="tests/test_sample.py" time="0">
      <skipped message="not configured" />
    </testcase>
    <testcase classname="tests.test_sample" name="test_error" file="tests/test_sample.py" time="0.03">
      <error message="api_key=hidden">RuntimeError: api_key=hidden</error>
    </testcase>
    <testcase classname="tests.test_sample" name="test_parameterized[card-1]" file="tests/test_sample.py" time="0.04">
      <properties><property name="nodeid" value="tests/test_sample.py::test_parameterized[card-1]" /></properties>
    </testcase>
  </testsuite>
</testsuites>
"""


class PytestIngestionTest(unittest.TestCase):
    def _repository(self, root: Path) -> None:
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_sample.py").write_text(
            """
def test_pass():
    pass

def test_fail():
    pass

def test_skip():
    pass

def test_error():
    pass

def test_parameterized(value=None):
    pass
""".lstrip(),
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "BugTrail Pytest Test"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "pytest@example.test"], check=True)
        subprocess.run(["git", "-C", str(root), "add", "."], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run(["git", "-C", str(root), "commit", "--quiet", "-m", "add pytest fixture"], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_report_parser_extracts_outcomes_parameters_and_redacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            path.write_text(REPORT, encoding="utf-8")
            report = parse_junit_report(path, run_id="run-1", run_timestamp_iso="2026-01-01T00:00:00+00:00")

            self.assertEqual(report.total, 5)
            self.assertEqual(report.passed, 2)
            self.assertEqual(report.failed, 1)
            self.assertEqual(report.skipped, 1)
            self.assertEqual(report.errors, 1)
            parameterized = next(case for case in report.test_cases if "parameterized" in case.name)
            self.assertEqual(parameterized.identity_source, "pytest_nodeid")
            self.assertEqual(parameterized.test_function, "test_parameterized")
            failed = next(case for case in report.test_cases if case.outcome == "failed")
            self.assertNotIn("super-secret", failed.failure_message or "")
            self.assertNotIn("my-password", failed.traceback or "")
            errored = next(case for case in report.test_cases if case.outcome == "error")
            self.assertNotIn("hidden", errored.traceback or "")

    def test_fallback_identity_missing_optional_fields_and_invalid_xml(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fallback = root / "fallback.xml"
            fallback.write_text(
                '<testsuite><testcase classname="module.Test" name="test_missing" /></testsuite>',
                encoding="utf-8",
            )
            report = parse_junit_report(fallback, run_id="fallback-run")
            self.assertEqual(report.total, 1)
            self.assertEqual(report.test_cases[0].identity_source, "fallback")
            self.assertEqual(report.test_cases[0].outcome, "passed")

            inferred = root / "inferred.xml"
            inferred.write_text('<testsuite name="pytest"><testcase classname="tests.test_payments" name="test_payment" /></testsuite>', encoding="utf-8")
            inferred_report = parse_junit_report(inferred, run_id="inferred-run")
            self.assertEqual(inferred_report.test_cases[0].source_file, "tests/test_payments.py")

            for content in ("", "<testsuite>"):
                invalid = root / f"invalid-{len(content)}.xml"
                invalid.write_text(content, encoding="utf-8")
                with self.assertRaises(JUnitReportError):
                    parse_junit_report(invalid)

    def test_ingestion_is_idempotent_separates_runs_persists_and_preserves_previous_milestones(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            root.mkdir()
            self._repository(root)
            report_path = root / "results.xml"
            report_path.write_text(REPORT, encoding="utf-8")
            analysis = PythonRepositoryAnalyzer(root).analyze()
            history = GitRepositoryAnalyzer(root).analyze()
            report_one = parse_junit_report(report_path, run_id="run-1")
            report_two = parse_junit_report(report_path, run_id="run-2")
            database_path = Path(directory) / "bugtrail.rl"

            with open_database(database_path) as connection:
                create_sample_graph(connection)
                ingest_analysis(connection, analysis, root, "pytest-test-repository")
                git_result = ingest_git_history(connection, history, root, analysis, "pytest-test-repository")
                first = ingest_pytest_report(connection, report_one, root, analysis, "pytest-test-repository")
                duplicate = ingest_pytest_report(connection, report_one, root, analysis, "pytest-test-repository")
                second_run = ingest_pytest_report(connection, report_two, root, analysis, "pytest-test-repository")

                self.assertEqual(first, duplicate)
                self.assertEqual(first.test_count, 5)
                self.assertEqual(first.result_count, 5)
                self.assertEqual(first.mapped_exercises_count, 5)
                self.assertEqual(git_result.commit_count, 1)
                self.assertEqual(second_run.run_id, "run-2")
                self.assertEqual(retrieve_sample_relationship(connection)["relationship_type"], "EXERCISES")

                nodes = connection.execute(
                    """
                    MATCH (node)
                    WHERE node.repository_id = $repository_id
                    RETURN node.entity_type AS entity_type, count(*) AS count
                    ORDER BY entity_type
                    """,
                    {"repository_id": first.repository_id},
                ).fetchall()
                self.assertEqual(
                    {row["entity_type"]: row["count"] for row in nodes},
                    {"Commit": 1, "File": 1, "Function": 5, "Module": 1, "Repository": 1, "Test": 5, "TestResult": 10, "TestRun": 2},
                )
                relationships = connection.execute(
                    """
                    MATCH ()-[relationship]->()
                    WHERE relationship.repository_id = $repository_id
                    RETURN relationship.relationship_type AS relationship_type, count(*) AS count
                    ORDER BY relationship_type
                    """,
                    {"repository_id": first.repository_id},
                ).fetchall()
                self.assertEqual(
                    {row["relationship_type"]: row["count"] for row in relationships},
                    {"CHANGED": 1, "EXERCISES": 5, "FOR_TEST": 10, "INCLUDES": 10, "DECLARES": 1, "DEFINES": 5, "CONTAINS": 1},
                )

            with open_database(database_path) as connection:
                self.assertEqual(retrieve_sample_relationship(connection)["test_name"], "test_payment_validation")
                self.assertEqual(
                    connection.execute("MATCH (run:TestRun) RETURN count(run) AS count").single()["count"],
                    2,
                )

    def test_pytest_execution_handles_missing_executable_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report_path = root / "results.xml"
            missing = run_pytest(root, report_path, 1, python_executable="definitely-not-a-python-executable")
            self.assertIsNotNone(missing.error)
            self.assertIsNone(missing.exit_code)

            with patch("src.bugtrail_ai.ingestion.pytest_runner.subprocess.run", side_effect=subprocess.TimeoutExpired(["pytest"], 1, output=b"token=secret")):
                timed_out = run_pytest(root, report_path, 1)
            self.assertTrue(timed_out.timed_out)
            self.assertNotIn("secret", timed_out.output)


if __name__ == "__main__":
    unittest.main()

