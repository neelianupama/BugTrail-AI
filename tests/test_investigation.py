"""Integration tests for the read-only investigation query service."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from src.bugtrail_ai.graph import create_sample_graph, open_database, retrieve_sample_relationship
from src.bugtrail_ai.ingestion import (
    GitRepositoryAnalyzer,
    PythonRepositoryAnalyzer,
    ingest_analysis,
    ingest_git_history,
    ingest_pytest_report,
    parse_junit_report,
)
from src.bugtrail_ai.investigation import InvestigationError, investigation_json, investigate_test, open_investigation_database
from src.bugtrail_ai.ingestion.parser import stable_id


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def stable_repository_id(root: Path) -> str:
    return stable_id("repository", root.resolve().as_posix())


def _report(path: Path, target_outcome: str, related_outcome: str, message: str = "failure") -> None:
    target_result = "<failure message=\"assertion failed\">Traceback: token=hidden</failure>" if target_outcome == "failed" else ""
    related_result = "<failure message=\"related failed\">related traceback</failure>" if related_outcome == "failed" else ""
    path.write_text(
        f"""<testsuite name=\"payments\">
        <testcase classname=\"tests.test_payment\" name=\"test_payment_failure\" file=\"tests/test_payment.py\" time=\"0.1\">
          <properties><property name=\"nodeid\" value=\"tests/test_payment.py::test_payment_failure\" /></properties>
          {target_result}
        </testcase>
        <testcase classname=\"tests.test_payment\" name=\"test_related_payment\" file=\"tests/test_payment.py\" time=\"0.2\">
          <properties><property name=\"nodeid\" value=\"tests/test_payment.py::test_related_payment\" /></properties>
          {related_result}
        </testcase>
        </testsuite>""",
        encoding="utf-8",
    )


class InvestigationTest(unittest.TestCase):
    def _repository(self, root: Path) -> None:
        source = root / "src"
        tests = root / "tests"
        source.mkdir()
        tests.mkdir()
        (source / "payments.py").write_text(
            """
def validate_payment():
    return normalize_payment()

def normalize_payment():
    return audit_payment()

def audit_payment():
    return missing_helper()
""".lstrip(),
            encoding="utf-8",
        )
        (tests / "test_payment.py").write_text(
            """
def test_payment_failure():
    pass

def test_related_payment():
    pass
""".lstrip(),
            encoding="utf-8",
        )
        _git(root, "init", "--quiet")
        _git(root, "config", "user.name", "BugTrail Investigation Test")
        _git(root, "config", "user.email", "investigation@example.test")
        _git(root, "add", ".")
        _git(root, "commit", "--quiet", "-m", "add payment implementation")

    def _ingest_fixture(self, root: Path, database: Path) -> None:
        analysis = PythonRepositoryAnalyzer(root).analyze()
        history = GitRepositoryAnalyzer(root).analyze()
        with open_database(database) as connection:
            create_sample_graph(connection)
            ingest_analysis(connection, analysis, root)
            ingest_git_history(connection, history, root, analysis)
            for run_id, target, related in (
                ("run-1", "failed", "passed"),
                ("run-2", "passed", "passed"),
                ("run-3", "failed", "failed"),
            ):
                report_path = root / f"{run_id}.xml"
                _report(report_path, target, related)
                report = parse_junit_report(report_path, run_id=run_id, run_timestamp_iso=f"2026-01-0{run_id[-1]}T00:00:00+00:00")
                ingest_pytest_report(connection, report, root, analysis)
            connection.execute(
                """
                MATCH (test:Test {identity: $target_identity, repository_id: $repository_id}), (definition:Function {name: 'validate_payment', repository_id: $repository_id})
                MERGE (test)-[relationship:EXERCISES {stable_id: $relationship_id}]->(definition)
                ON CREATE SET relationship.repository_id = $repository_id,
                              relationship.relationship_type = 'EXERCISES',
                              relationship.mapping = 'synthetic-fixture'
                """,
                {
                    "target_identity": "tests/test_payment.py::test_payment_failure",
                    "relationship_id": "fixture-exercises-target",
                    "repository_id": stable_repository_id(root),
                },
            )
            connection.execute(
                """
                MATCH (test:Test {identity: $target_identity, repository_id: $repository_id}), (definition:Function {name: 'validate_payment', repository_id: $repository_id})
                MERGE (test)-[relationship:EXERCISES {stable_id: $relationship_id}]->(definition)
                ON CREATE SET relationship.repository_id = $repository_id,
                              relationship.relationship_type = 'EXERCISES',
                              relationship.mapping = 'synthetic-fixture'
                """,
                {
                    "target_identity": "tests/test_payment.py::test_related_payment",
                    "relationship_id": "fixture-exercises-related",
                    "repository_id": stable_repository_id(root),
                },
            )

    def test_investigation_retrieves_graph_evidence_and_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            root.mkdir()
            self._repository(root)
            database = Path(directory) / "bugtrail.rl"
            self._ingest_fixture(root, database)

            with open_investigation_database(database) as connection:
                result = investigate_test(connection, root, "tests/test_payment.py::test_payment_failure", traversal_depth=3, result_limit=100)
                repeat = investigate_test(connection, root, "tests/test_payment.py::test_payment_failure", traversal_depth=3, result_limit=100)

                self.assertEqual(result.to_dict(), repeat.to_dict())
                self.assertEqual(result.selected_run["run_id"], "run-3")
                self.assertEqual(result.selected_run["outcome"], "failed")
                self.assertEqual(len(result.historical_failures), 2)
                self.assertTrue(any(item.evidence_type == "exercised_definition" and item.properties["name"] == "validate_payment" for item in result.code_dependencies))
                self.assertTrue(any(item.evidence_type == "call" and item.properties["target_name"] == "audit_payment" for item in result.code_dependencies))
                self.assertTrue(any(item.evidence_type == "unresolved_call" for item in result.code_dependencies))
                self.assertEqual(len(result.related_tests), 1)
                self.assertEqual(result.related_tests[0].properties["outcome"], "failed")
                self.assertEqual(len(result.related_tests[0].properties["historical_failures"]), 1)
                self.assertTrue(result.relevant_commits)
                self.assertTrue(any("EXERCISES" in path.relationships for path in result.evidence_paths))
                self.assertTrue(any("CHANGED" in path.relationships for path in result.evidence_paths))
                self.assertEqual(investigation_json(result), investigation_json(repeat))
                self.assertTrue(any("Some call targets remain unresolved" in unknown for unknown in result.unknowns))

                with self.assertRaises(Exception):
                    connection.execute("CREATE (:ShouldNotBeWritten {value: 1})")

            with open_investigation_database(database) as connection:
                self.assertEqual(retrieve_sample_relationship(connection)["test_name"], "test_payment_validation")

    def test_selection_errors_depth_limits_missing_mapping_and_no_commits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            root.mkdir()
            self._repository(root)
            database = Path(directory) / "bugtrail.rl"
            self._ingest_fixture(root, database)
            with open_investigation_database(database) as connection:
                with self.assertRaises(InvestigationError):
                    investigate_test(connection, root, "does-not-exist")
                with self.assertRaises(InvestigationError):
                    investigate_test(connection, root, "tests/test_payment.py::test_payment_failure", run_id="run-2")
                with self.assertRaises(ValueError):
                    investigate_test(connection, root, "tests/test_payment.py::test_payment_failure", traversal_depth=0)

                shallow = investigate_test(connection, root, "tests/test_payment.py::test_payment_failure", traversal_depth=1, result_limit=2)
                self.assertTrue(all(item.properties.get("hops", 1) <= 1 for item in shallow.code_dependencies if item.evidence_type in {"call", "unresolved_call"}))

            no_git_database = Path(directory) / "no_git.rl"
            with open_database(no_git_database) as connection:
                analysis = PythonRepositoryAnalyzer(root).analyze()
                ingest_analysis(connection, analysis, root)
                report_path = root / "missing-map.xml"
                report_path.write_text("<testsuite name=\"other\"><testcase name=\"unknown_test\"><failure message=\"failure\">traceback</failure></testcase></testsuite>", encoding="utf-8")
                report = parse_junit_report(report_path, run_id="no-git-run", run_timestamp_iso="2026-02-01T00:00:00+00:00")
                ingest_pytest_report(connection, report, root, analysis)
            with open_investigation_database(no_git_database) as connection:
                # The fallback identity is deterministic but is intentionally not guessed here.
                rows = connection.execute("MATCH (test:Test) RETURN test.identity AS identity").fetchall()
                fallback_id = rows[0]["identity"]
                result = investigate_test(connection, root, fallback_id, run_id="no-git-run")
                unknowns = " ".join(result.unknowns).lower()
                self.assertIn("no relevant changed commit", unknowns)
                self.assertIn("no exercises mapping", unknowns)


if __name__ == "__main__":
    unittest.main()

