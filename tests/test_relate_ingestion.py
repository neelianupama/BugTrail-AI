"""Relate integration tests for Milestone 3."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.bugtrail_ai.graph import create_sample_graph, open_database, retrieve_sample_relationship
from src.bugtrail_ai.ingestion import (
    PythonRepositoryAnalyzer,
    calls_for_function,
    definitions_in_file,
    functions_in_module,
    imports_for_file,
    ingest_analysis,
    repository_summary,
)


class RelateIngestionTest(unittest.TestCase):
    def test_ingestion_is_idempotent_preserves_milestone_one_and_persists(self) -> None:
        repository_path = Path("sample_repository").resolve()
        analysis = PythonRepositoryAnalyzer(repository_path).analyze()

        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "bugtrail.rl"
            with open_database(database_path) as connection:
                create_sample_graph(connection)
                first = ingest_analysis(connection, analysis, repository_path, "sample-repository-test")
                second = ingest_analysis(connection, analysis, repository_path, "sample-repository-test")

                self.assertEqual(first, second)
                self.assertEqual(
                    retrieve_sample_relationship(connection)["relationship_type"],
                    "EXERCISES",
                )
                self.assertEqual(repository_summary(connection, first.repository_id)["file_count"], 5)

                app_file = next(record for record in analysis.files if record.relative_path == "app.py")
                app_module = next(record for record in analysis.modules if record.relative_path == "app.py")
                process_function = next(
                    record for record in analysis.definitions if record.qualified_name == "process_payment"
                )

                definitions = definitions_in_file(connection, app_file.id)
                self.assertEqual([row["name"] for row in definitions], ["process_payment"])

                imports = imports_for_file(connection, app_file.id)
                self.assertEqual({row["module"] for row in imports}, {"models", "payments"})

                calls = calls_for_function(connection, process_function.id)
                self.assertIn("validate_payment", {row["target"] for row in calls})
                self.assertIn("Payment", {row["target"] for row in calls})

                module_functions = functions_in_module(connection, app_module.id)
                self.assertIn("process_payment", {row["name"] for row in module_functions})

                node_counts = connection.execute(
                    """
                    MATCH (node)
                    WHERE node.repository_id = $repository_id
                    RETURN node.entity_type AS entity_type, count(*) AS count
                    ORDER BY entity_type
                    """,
                    {"repository_id": first.repository_id},
                ).fetchall()
                self.assertEqual(
                    {row["entity_type"]: row["count"] for row in node_counts},
                    {
                        "Class": 1,
                        "File": 5,
                        "Function": 6,
                        "Module": 5,
                        "Reference": 5,
                        "Repository": 1,
                    },
                )
                relationship_counts = connection.execute(
                    """
                    MATCH ()-[relationship]->()
                    WHERE relationship.repository_id = $repository_id
                    RETURN relationship.relationship_type AS relationship_type,
                           count(*) AS count
                    ORDER BY relationship_type
                    """,
                    {"repository_id": first.repository_id},
                ).fetchall()
                self.assertEqual(
                    {row["relationship_type"]: row["count"] for row in relationship_counts},
                    {
                        "CALLS": 10,
                        "CONTAINS": 7,
                        "DECLARES": 5,
                        "DEFINES": 7,
                        "IMPORTS": 4,
                    },
                )

            with open_database(database_path) as connection:
                self.assertEqual(repository_summary(connection, first.repository_id)["file_count"], 5)
                self.assertEqual(
                    retrieve_sample_relationship(connection)["test_name"],
                    "test_payment_validation",
                )


if __name__ == "__main__":
    unittest.main()

