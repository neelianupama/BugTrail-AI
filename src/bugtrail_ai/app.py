"""Command-line entry point for BugTrail AI Milestone 1."""

from __future__ import annotations

import logging
from pathlib import Path

from .graph import create_sample_graph, open_database, retrieve_sample_relationship

LOGGER = logging.getLogger(__name__)
DATABASE_PATH = Path(__file__).resolve().parents[2] / "data" / "bugtrail.rl"


def main() -> None:
    """Create and query the persistent sample graph."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        with open_database(DATABASE_PATH) as connection:
            create_sample_graph(connection)
            relationship = retrieve_sample_relationship(connection)
        print(relationship)
    except Exception:
        LOGGER.exception("BugTrail AI Milestone 1 failed")
        raise


if __name__ == "__main__":
    main()

