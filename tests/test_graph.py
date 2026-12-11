"""Basic persistence and idempotency tests for Milestone 1."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.bugtrail_ai.graph import (
    create_sample_graph,
    open_database,
    retrieve_sample_relationship,
)


class GraphTest(unittest.TestCase):
    def test_graph_is_idempotent_and_persists_after_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "bugtrail.rl"

            with open_database(database_path) as connection:
                create_sample_graph(connection)
                self.assertEqual(
                    retrieve_sample_relationship(connection),
                    {
                        "test_name": "test_payment_validation",
                        "relationship_type": "EXERCISES",
                        "function_name": "validate_payment",
                    },
                )

            with open_database(database_path) as connection:
                create_sample_graph(connection)
                counts = connection.execute(
                    """
                    MATCH (test:Test {name: $test_name})
                    OPTIONAL MATCH (function:Function {name: $function_name})
                    OPTIONAL MATCH (test)-[relationship:EXERCISES]->(function)
                    RETURN count(DISTINCT test) AS tests,
                           count(DISTINCT function) AS functions,
                           count(DISTINCT relationship) AS relationships
                    """,
                    {
                        "test_name": "test_payment_validation",
                        "function_name": "validate_payment",
                    },
                ).single()
                self.assertEqual(counts["tests"], 1)
                self.assertEqual(counts["functions"], 1)
                self.assertEqual(counts["relationships"], 1)

            with open_database(database_path) as connection:
                self.assertEqual(
                    retrieve_sample_relationship(connection)["relationship_type"],
                    "EXERCISES",
                )


if __name__ == "__main__":
    unittest.main()

