"""Persistent Relate graph operations for BugTrail AI Milestone 1."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import relate

LOGGER = logging.getLogger(__name__)

CREATE_SAMPLE_GRAPH = """
MERGE (test:Test {name: $test_name})
MERGE (function:Function {name: $function_name})
MERGE (test)-[:EXERCISES]->(function)
"""

GET_SAMPLE_RELATIONSHIP = """
MATCH (test:Test {name: $test_name})-[relationship:EXERCISES]->
      (function:Function {name: $function_name})
RETURN test.name AS test_name,
       type(relationship) AS relationship_type,
       function.name AS function_name
"""


def open_database(database_path: Path) -> relate.Connection:
    """Open or create a writable Relate directory store."""
    database_path.parent.mkdir(parents=True, exist_ok=True)
    LOGGER.info("Opening Relate database at %s", database_path)
    return relate.connect(database=str(database_path), namespace="neo4j")


def create_sample_graph(connection: relate.Connection) -> None:
    """Create the sample nodes and relationship idempotently."""
    connection.execute(
        CREATE_SAMPLE_GRAPH,
        {
            "test_name": "test_payment_validation",
            "function_name": "validate_payment",
        },
    )
    LOGGER.info("Sample graph created or already present")


def retrieve_sample_relationship(connection: relate.Connection) -> dict[str, Any]:
    """Retrieve the sample relationship and return it as a plain dictionary."""
    row = connection.execute(
        GET_SAMPLE_RELATIONSHIP,
        {
            "test_name": "test_payment_validation",
            "function_name": "validate_payment",
        },
    ).single()
    if row is None:
        raise LookupError("Expected EXERCISES relationship was not found")
    result = row.data()
    LOGGER.info("Retrieved relationship: %s", result)
    return result

