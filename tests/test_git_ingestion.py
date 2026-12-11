"""Deterministic Git extraction and Relate persistence tests."""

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
)


def _git(repository: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


class GitIngestionTest(unittest.TestCase):
    def _create_repository(self, root: Path) -> None:
        _git(root, "init", "--quiet")
        _git(root, "config", "user.name", "BugTrail Test")
        _git(root, "config", "user.email", "bugtrail@example.test")
        (root / "tracked.py").write_text("def tracked():\n    return 1\n", encoding="utf-8")
        (root / "deleted.py").write_text("def deleted():\n    return 1\n", encoding="utf-8")
        (root / "rename_me.py").write_text("def renamed():\n    return 1\n", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "commit", "--quiet", "-m", "initial repository")

        (root / "tracked.py").write_text("def tracked():\n    return 2\n", encoding="utf-8")
        (root / "deleted.py").unlink()
        (root / "added.py").write_text("def added():\n    return 1\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "--quiet", "-m", "modify add and delete")

        _git(root, "mv", "rename_me.py", "renamed.py")
        _git(root, "commit", "--quiet", "-m", "rename file")

    def test_metadata_and_change_types_are_extracted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            root.mkdir()
            self._create_repository(root)
            history = GitRepositoryAnalyzer(root, history_limit=100).analyze()

            self.assertEqual(len(history.commits), 3)
            self.assertFalse(history.errors)
            self.assertEqual(len(history.commits[0].sha), 40)
            self.assertEqual(history.commits[0].author_name, "BugTrail Test")
            self.assertEqual(history.commits[0].author_email, "bugtrail@example.test")
            self.assertEqual(len(history.commits[0].parents), 1)
            self.assertEqual(history.commits[0].message, "rename file")

            changes = [change for commit in history.commits for change in commit.changed_files]
            self.assertEqual(
                {change.change_type for change in changes},
                {"added", "modified", "deleted", "renamed"},
            )
            renamed = next(change for change in changes if change.change_type == "renamed")
            self.assertEqual(renamed.old_path, "rename_me.py")
            self.assertEqual(renamed.path, "renamed.py")
            modified = next(change for change in changes if change.change_type == "modified")
            self.assertEqual(modified.added_lines, 1)
            self.assertEqual(modified.deleted_lines, 1)

    def test_empty_and_non_git_repositories_are_graceful(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            empty = root / "empty"
            empty.mkdir()
            empty_history = GitRepositoryAnalyzer(empty).analyze()
            self.assertEqual(empty_history.commits, ())
            self.assertTrue(empty_history.errors)

            git_empty = root / "git_empty"
            git_empty.mkdir()
            _git(git_empty, "init", "--quiet")
            git_empty_history = GitRepositoryAnalyzer(git_empty).analyze()
            self.assertEqual(git_empty_history.commits, ())

    def test_git_graph_is_idempotent_persistent_and_preserves_previous_milestones(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            root.mkdir()
            self._create_repository(root)
            analysis = PythonRepositoryAnalyzer(root).analyze()
            history = GitRepositoryAnalyzer(root).analyze()
            database_path = Path(directory) / "bugtrail.rl"

            with open_database(database_path) as connection:
                create_sample_graph(connection)
                ingest_analysis(connection, analysis, root, "git-test-repository")
                first = ingest_git_history(connection, history, root, analysis, "git-test-repository")
                second = ingest_git_history(connection, history, root, analysis, "git-test-repository")

                self.assertEqual(first, second)
                self.assertEqual(first.commit_count, 3)
                self.assertEqual(first.changed_file_count, 7)
                self.assertEqual(first.relationship_counts["PARENT_OF"], 2)
                self.assertEqual(
                    retrieve_sample_relationship(connection)["relationship_type"],
                    "EXERCISES",
                )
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
                        "Commit": 3,
                        "File": 3,
                        "Function": 3,
                        "HistoricalFileReference": 2,
                        "Module": 3,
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
                        "CHANGED": 7,
                        "CONTAINS": 3,
                        "DECLARES": 3,
                        "DEFINES": 3,
                        "PARENT_OF": 2,
                    },
                )

            with open_database(database_path) as connection:
                self.assertEqual(
                    retrieve_sample_relationship(connection)["test_name"],
                    "test_payment_validation",
                )
                commit_count = connection.execute(
                    "MATCH (commit:Commit) WHERE commit.repository_id = $repository_id RETURN count(*) AS count",
                    {"repository_id": first.repository_id},
                ).single()["count"]
                self.assertEqual(commit_count, 3)


if __name__ == "__main__":
    unittest.main()

