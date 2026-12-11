"""Persist extracted Git history in the existing Relate graph."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import relate

from .git import GitCommit, GitFileChange, GitHistory
from .models import AnalysisResult
from .parser import stable_id
from .relate_graph import (
    GraphIngestionError,
    _merge_node,
    _merge_relationship,
    _node_properties,
    _repository_id,
)

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class GitIngestionReport:
    repository_id: str
    commit_count: int
    changed_file_count: int
    node_counts: dict[str, int]
    relationship_counts: dict[str, int]
    errors: tuple[str, ...]


def _existing_file_ids(connection: relate.Connection, repository_id: str) -> dict[str, str]:
    rows = connection.execute(
        """
        MATCH (file:File {repository_id: $repository_id})
        RETURN file.relative_path AS relative_path, file.stable_id AS stable_id
        """,
        {"repository_id": repository_id},
    ).fetchall()
    return {row["relative_path"]: row["stable_id"] for row in rows if row["relative_path"]}


def _historical_reference_id(repository_id: str, path: str) -> str:
    return stable_id("historical_file", repository_id, path)


def _commit_properties(repository_id: str, commit: GitCommit) -> dict[str, Any]:
    return _node_properties(
        repository_id=repository_id,
        entity_type="Commit",
        name=commit.sha,
        stable_id=commit.sha,
        sha=commit.sha,
        message=commit.message,
        author_name=commit.author_name,
        author_email=commit.author_email,
        timestamp=commit.timestamp,
        timestamp_iso=commit.timestamp_iso,
        parent_shas=list(commit.parents),
    )


def ingest_git_history(
    connection: relate.Connection,
    history: GitHistory,
    repository_path,
    analysis: AnalysisResult | None = None,
    repository_identifier: str | None = None,
) -> GitIngestionReport:
    """Persist commits and file changes idempotently in one transaction."""
    repository_id = _repository_id(repository_path, repository_identifier)
    file_ids = {
        record.relative_path: record.id
        for record in analysis.files
    } if analysis is not None else _existing_file_ids(connection, repository_id)
    node_counts = {"Commit": 0, "HistoricalFileReference": 0}
    relationship_counts = {"CHANGED": 0, "PARENT_OF": 0}
    changed_file_count = 0
    counted_commit_nodes: set[str] = set()
    counted_historical_nodes: set[str] = set()

    try:
        connection.autocommit = False
        _merge_node(
            connection,
            "Repository",
            _node_properties(
                repository_id=repository_id,
                entity_type="Repository",
                name=repository_path.name,
                stable_id=repository_id,
                path=repository_path.resolve().as_posix(),
            ),
        )
        for commit in history.commits:
            _merge_node(connection, "Commit", _commit_properties(repository_id, commit))
            counted_commit_nodes.add(commit.sha)

            for parent_sha in commit.parents:
                _merge_node(
                    connection,
                    "Commit",
                    _node_properties(
                        repository_id=repository_id,
                        entity_type="Commit",
                        name=parent_sha,
                        stable_id=parent_sha,
                        sha=parent_sha,
                    ),
                )
                counted_commit_nodes.add(parent_sha)
                relationship_id = stable_id("relationship", parent_sha, "PARENT_OF", commit.sha)
                _merge_relationship(
                    connection,
                    "PARENT_OF",
                    parent_sha,
                    commit.sha,
                    relationship_id,
                    {"repository_id": repository_id, "relationship_type": "PARENT_OF"},
                )
                relationship_counts["PARENT_OF"] += 1

            for index, change in enumerate(commit.changed_files):
                changed_file_count += 1
                target_id = file_ids.get(change.path)
                if target_id is None:
                    target_id = _historical_reference_id(repository_id, change.path)
                    _merge_node(
                        connection,
                        "HistoricalFileReference",
                        _node_properties(
                            repository_id=repository_id,
                            entity_type="HistoricalFileReference",
                            name=change.path,
                            stable_id=target_id,
                            relative_path=change.path,
                            historical=True,
                        ),
                    )
                    counted_historical_nodes.add(target_id)
                relationship_id = stable_id("relationship", commit.sha, "CHANGED", str(index), change.path, change.old_path or "")
                _merge_relationship(
                    connection,
                    "CHANGED",
                    commit.sha,
                    target_id,
                    relationship_id,
                    {
                        "repository_id": repository_id,
                        "relationship_type": "CHANGED",
                        "path": change.path,
                        "old_path": change.old_path,
                        "change_type": change.change_type,
                        "added_lines": change.added_lines,
                        "deleted_lines": change.deleted_lines,
                    },
                )
                relationship_counts["CHANGED"] += 1
        connection.commit()
    except Exception as exc:
        try:
            connection.rollback()
        except Exception:
            LOGGER.exception("Failed to roll back Git graph ingestion")
        raise GraphIngestionError(f"Failed to ingest Git history: {exc}") from exc
    finally:
        connection.autocommit = True

    node_counts["Commit"] = len(counted_commit_nodes)
    node_counts["HistoricalFileReference"] = len(counted_historical_nodes)
    return GitIngestionReport(
        repository_id=repository_id,
        commit_count=len(history.commits),
        changed_file_count=changed_file_count,
        node_counts=node_counts,
        relationship_counts=relationship_counts,
        errors=history.errors,
    )

