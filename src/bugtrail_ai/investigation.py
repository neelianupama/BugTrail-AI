"""Read-only, graph-powered investigation queries for failed pytest tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

import relate

from .ingestion.parser import stable_id
from .investigation_models import EvidenceItem, EvidencePath, InvestigationResult


class InvestigationError(LookupError):
    """Raised when an investigation target cannot be selected."""


def open_investigation_database(database_path: Path) -> relate.Connection:
    """Open an existing Relate store read-only; no graph writes are possible."""
    return relate.connect(database=str(database_path), namespace="neo4j", read_only=True)


def _rows(connection: relate.Connection, query: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [row.data() for row in connection.execute(query, params).fetchall()]


def _stable_evidence(investigation_id: str, evidence_type: str, *parts: str) -> str:
    return stable_id("evidence", investigation_id, evidence_type, *parts)


def _path(investigation_id: str, nodes: Iterable[str], relationships: Iterable[str], description: str) -> EvidencePath:
    node_tuple = tuple(nodes)
    relationship_tuple = tuple(relationships)
    return EvidencePath(
        path_id=stable_id("path", investigation_id, *node_tuple, *relationship_tuple),
        node_ids=node_tuple,
        relationships=relationship_tuple,
        description=description,
    )


def _select_test_and_failure(
    connection: relate.Connection,
    repository_id: str,
    test_identifier: str,
    run_id: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    test_rows = _rows(
        connection,
        """
        MATCH (test:Test)
        WHERE test.repository_id = $repository_id
          AND (test.stable_id = $test_identifier
               OR test.identity = $test_identifier
               OR test.name = $test_identifier)
        RETURN test.stable_id AS test_id,
               test.name AS name,
               test.identity AS identity,
               test.identity_source AS identity_source,
               test.source_file AS source_file,
               test.test_function AS test_function,
               test.classname AS classname
        ORDER BY test.stable_id
        LIMIT 100
        """,
        {"repository_id": repository_id, "test_identifier": test_identifier},
    )
    if not test_rows:
        raise InvestigationError(f"Unknown test: {test_identifier}")
    test = test_rows[0]
    result_rows = _rows(
        connection,
        """
        MATCH (run:TestRun)-[:INCLUDES]->(result:TestResult)-[:FOR_TEST]->(test:Test {stable_id: $test_id})
        WHERE run.repository_id = $repository_id
          AND result.outcome IN ['failed', 'error']
          AND ($run_id IS NULL OR run.run_id = $run_id)
        RETURN run.stable_id AS run_node_id,
               run.run_id AS run_id,
               run.run_timestamp_iso AS run_timestamp_iso,
               result.stable_id AS result_id,
               result.outcome AS outcome,
               result.duration_seconds AS duration_seconds,
               result.failure_message AS failure_message,
               result.traceback AS traceback
        ORDER BY run.run_timestamp_iso DESC, run.run_id DESC, result.stable_id DESC
        LIMIT 100
        """,
        {"repository_id": repository_id, "test_id": test["test_id"], "run_id": run_id},
    )
    if not result_rows:
        qualifier = f" in run {run_id}" if run_id else ""
        raise InvestigationError(f"Test has no failed or error result{qualifier}: {test_identifier}")
    return test, result_rows[0]


def _query_exercised(connection: relate.Connection, repository_id: str, test_id: str, limit: int) -> list[dict[str, Any]]:
    return _rows(
        connection,
        """
        MATCH (test:Test {stable_id: $test_id})-[:EXERCISES]->(definition)
        WHERE test.repository_id = $repository_id
          AND definition.repository_id = $repository_id
        RETURN DISTINCT definition.stable_id AS definition_id,
               definition.entity_type AS entity_type,
               definition.name AS name,
               definition.qualified_name AS qualified_name,
               definition.relative_path AS relative_path,
               definition.line AS line,
               definition.definition_kind AS definition_kind
        ORDER BY definition.relative_path, definition.line, definition.qualified_name
        LIMIT $limit
        """,
        {"repository_id": repository_id, "test_id": test_id, "limit": limit},
    )


def _query_files(connection: relate.Connection, repository_id: str, definition_ids: list[str], limit: int) -> list[dict[str, Any]]:
    if not definition_ids:
        return []
    return _rows(
        connection,
        """
        MATCH (file:File)-[:DEFINES]->(definition)
        WHERE file.repository_id = $repository_id AND definition.stable_id IN $definition_ids
        RETURN DISTINCT file.stable_id AS file_id,
               file.relative_path AS relative_path,
               file.module_name AS module_name
        ORDER BY file.relative_path
        LIMIT $limit
        """,
        {"repository_id": repository_id, "definition_ids": definition_ids, "limit": limit},
    )


def _query_imports(connection: relate.Connection, repository_id: str, file_ids: list[str], limit: int) -> list[dict[str, Any]]:
    if not file_ids:
        return []
    return _rows(
        connection,
        """
        MATCH (file:File)-[relationship:IMPORTS]->(module:Module)
        WHERE file.repository_id = $repository_id AND file.stable_id IN $file_ids
        RETURN file.stable_id AS file_id,
               file.relative_path AS relative_path,
               module.stable_id AS module_id,
               module.name AS module,
               relationship.imported_symbol AS imported_symbol,
               relationship.alias AS alias,
               relationship.line AS line
        ORDER BY file.relative_path, relationship.line, module.name
        LIMIT $limit
        """,
        {"repository_id": repository_id, "file_ids": file_ids, "limit": limit},
    )


def _query_calls(
    connection: relate.Connection,
    repository_id: str,
    definition_ids: list[str],
    depth: int,
    limit: int,
) -> list[dict[str, Any]]:
    if not definition_ids:
        return []
    # The depth is validated as an integer before being embedded in the query;
    # all data values remain named parameters.
    return _rows(
        connection,
        f"""
        MATCH path=(source)-[:CALLS*1..{depth}]->(target)
        WHERE source.repository_id = $repository_id
          AND source.stable_id IN $definition_ids
          AND target.repository_id = $repository_id
        RETURN DISTINCT source.stable_id AS source_id,
               source.name AS source_name,
               target.stable_id AS target_id,
               target.entity_type AS target_type,
               target.name AS target_name,
               target.relative_path AS target_file,
               target.reference_type AS reference_type,
               target.target AS unresolved_target,
               length(path) AS hops
        ORDER BY source_id, hops, target_id
        LIMIT $limit
        """,
        {"repository_id": repository_id, "definition_ids": definition_ids, "limit": limit},
    )


def _query_commits(
    connection: relate.Connection,
    repository_id: str,
    file_ids: list[str],
    file_paths: list[str],
    limit: int,
) -> list[dict[str, Any]]:
    if not file_ids and not file_paths:
        return []
    return _rows(
        connection,
        """
        MATCH (commit:Commit)-[change:CHANGED]->(target)
        WHERE commit.repository_id = $repository_id
          AND (target.stable_id IN $file_ids
               OR target.relative_path IN $file_paths
               OR change.path IN $file_paths)
        RETURN DISTINCT commit.stable_id AS commit_sha,
               target.stable_id AS target_id,
               commit.message AS message,
               commit.author_name AS author_name,
               commit.author_email AS author_email,
               commit.timestamp_iso AS timestamp_iso,
               change.path AS path,
               change.old_path AS old_path,
               change.change_type AS change_type,
               change.added_lines AS added_lines,
               change.deleted_lines AS deleted_lines
        ORDER BY timestamp_iso DESC, commit_sha DESC, path
        LIMIT $limit
        """,
        {"repository_id": repository_id, "file_ids": file_ids, "file_paths": file_paths, "limit": limit},
    )


def _query_parents(connection: relate.Connection, repository_id: str, commit_ids: list[str], limit: int) -> list[dict[str, Any]]:
    if not commit_ids:
        return []
    return _rows(
        connection,
        """
        MATCH (parent:Commit)-[:PARENT_OF]->(commit:Commit)
        WHERE parent.repository_id = $repository_id AND commit.stable_id IN $commit_ids
        RETURN parent.stable_id AS parent_sha, commit.stable_id AS child_sha
        ORDER BY child_sha, parent_sha
        LIMIT $limit
        """,
        {"repository_id": repository_id, "commit_ids": commit_ids, "limit": limit},
    )


def _query_related_tests(
    connection: relate.Connection,
    repository_id: str,
    target_test_id: str,
    definition_ids: list[str],
    limit: int,
) -> list[dict[str, Any]]:
    if not definition_ids:
        return []
    return _rows(
        connection,
        """
        MATCH (related:Test)-[:EXERCISES]->(definition)
        WHERE related.repository_id = $repository_id
          AND related.stable_id <> $target_test_id
          AND definition.repository_id = $repository_id
          AND definition.stable_id IN $definition_ids
        OPTIONAL MATCH (run:TestRun)-[:INCLUDES]->(result:TestResult)-[:FOR_TEST]->(related)
        WHERE run.repository_id = $repository_id
        RETURN related.stable_id AS test_id,
               related.identity AS identity,
               related.source_file AS source_file,
               related.test_function AS test_function,
               definition.stable_id AS shared_definition_id,
               definition.name AS shared_definition_name,
               run.run_id AS run_id,
               run.run_timestamp_iso AS run_timestamp_iso,
               result.stable_id AS result_id,
               result.outcome AS outcome,
               result.failure_message AS failure_message,
               result.traceback AS traceback
        ORDER BY test_id, run_timestamp_iso DESC, run_id DESC, result_id DESC
        LIMIT $limit
        """,
        {"repository_id": repository_id, "target_test_id": target_test_id, "definition_ids": definition_ids, "limit": limit},
    )


def _query_historical_failures(connection: relate.Connection, repository_id: str, test_id: str, limit: int) -> list[dict[str, Any]]:
    return _rows(
        connection,
        """
        MATCH (run:TestRun)-[:INCLUDES]->(result:TestResult)-[:FOR_TEST]->(test:Test {stable_id: $test_id})
        WHERE run.repository_id = $repository_id AND result.outcome IN ['failed', 'error']
        RETURN run.run_id AS run_id,
               run.run_timestamp_iso AS run_timestamp_iso,
               result.stable_id AS result_id,
               result.outcome AS outcome,
               result.failure_message AS failure_message,
               result.traceback AS traceback
        ORDER BY run.run_timestamp_iso DESC, run.run_id DESC, result_id DESC
        LIMIT $limit
        """,
        {"repository_id": repository_id, "test_id": test_id, "limit": limit},
    )


def investigate_test(
    connection: relate.Connection,
    repository_path: Path,
    test_identifier: str,
    run_id: str | None = None,
    traversal_depth: int = 2,
    result_limit: int = 100,
) -> InvestigationResult:
    """Investigate a failed test using only read-only Cypher queries."""
    if traversal_depth < 1:
        raise ValueError("traversal_depth must be at least 1")
    if result_limit < 1:
        raise ValueError("result_limit must be at least 1")
    repository_id = stable_id("repository", repository_path.resolve().as_posix())
    test, selected = _select_test_and_failure(connection, repository_id, test_identifier, run_id)
    investigation_id = stable_id("investigation", repository_id, test["test_id"], selected["run_id"])

    definitions = _query_exercised(connection, repository_id, test["test_id"], result_limit)
    definition_ids = [row["definition_id"] for row in definitions]
    files = _query_files(connection, repository_id, definition_ids, result_limit)
    file_ids = [row["file_id"] for row in files]
    file_paths = [row["relative_path"] for row in files]
    imports = _query_imports(connection, repository_id, file_ids, result_limit)
    calls = _query_calls(connection, repository_id, definition_ids, traversal_depth, result_limit)
    commits = _query_commits(connection, repository_id, file_ids, file_paths, result_limit)
    commit_ids = sorted({row["commit_sha"] for row in commits})
    parents = _query_parents(connection, repository_id, commit_ids, result_limit)
    related_rows = _query_related_tests(connection, repository_id, test["test_id"], definition_ids, result_limit)
    historical_rows = _query_historical_failures(connection, repository_id, test["test_id"], result_limit)

    direct_facts: list[EvidenceItem] = [
        EvidenceItem(
            evidence_id=_stable_evidence(investigation_id, "test", test["test_id"]),
            evidence_type="test",
            node_ids=(test["test_id"],),
            relationship_path=(),
            description=f"Selected test {test.get('identity') or test.get('name') or test['test_id']}.",
            file_path=test.get("source_file"),
            properties=test,
        ),
        EvidenceItem(
            evidence_id=_stable_evidence(investigation_id, "result", selected["result_id"]),
            evidence_type="failed_test_result",
            node_ids=(selected["run_node_id"], selected["result_id"], test["test_id"]),
            relationship_path=("INCLUDES", "FOR_TEST"),
            description=f"Selected {selected['outcome']} result from run {selected['run_id']}.",
            properties=selected,
        ),
    ]
    code_dependencies: list[EvidenceItem] = []
    for definition in definitions:
        code_dependencies.append(
            EvidenceItem(
                evidence_id=_stable_evidence(investigation_id, "definition", definition["definition_id"]),
                evidence_type="exercised_definition",
                node_ids=(test["test_id"], definition["definition_id"]),
                relationship_path=("EXERCISES",),
                description=f"Test exercises {definition['entity_type']} {definition['qualified_name']}.",
                file_path=definition.get("relative_path"),
                properties=definition,
            )
        )
    for file in files:
        code_dependencies.append(
            EvidenceItem(
                evidence_id=_stable_evidence(investigation_id, "file", file["file_id"]),
                evidence_type="definition_file",
                node_ids=(file["file_id"], *[definition["definition_id"] for definition in definitions if definition.get("relative_path") == file.get("relative_path")]),
                relationship_path=("DEFINES",),
                description=f"Definition is declared in {file['relative_path']}.",
                file_path=file["relative_path"],
                properties=file,
            )
        )
    for imported in imports:
        code_dependencies.append(
            EvidenceItem(
                evidence_id=_stable_evidence(investigation_id, "import", imported["file_id"], imported["module_id"]),
                evidence_type="import",
                node_ids=(imported["file_id"], imported["module_id"]),
                relationship_path=("IMPORTS",),
                description=f"{imported['relative_path']} imports {imported['module']}.",
                file_path=imported["relative_path"],
                properties=imported,
            )
        )
    for call in calls:
        target_label = "unresolved reference" if call.get("reference_type") else "target"
        code_dependencies.append(
            EvidenceItem(
                evidence_id=_stable_evidence(investigation_id, "call", call["source_id"], call["target_id"], str(call["hops"])),
                evidence_type="unresolved_call" if call.get("reference_type") else "call",
                node_ids=(call["source_id"], call["target_id"]),
                relationship_path=("CALLS",),
                description=f"{call['source_name']} calls {target_label} {call.get('target_name') or call.get('unresolved_target')}; hops={call['hops']}.",
                file_path=call.get("target_file"),
                properties=call,
            )
        )

    relevant_commits: list[EvidenceItem] = []
    for commit in commits:
        relevant_commits.append(
            EvidenceItem(
                evidence_id=_stable_evidence(investigation_id, "commit", commit["commit_sha"], commit["path"]),
                evidence_type="commit_change",
                node_ids=tuple(node_id for node_id in (commit["commit_sha"], commit.get("target_id")) if node_id),
                relationship_path=("CHANGED",),
                description=f"Commit {commit['commit_sha']} changed {commit['path']} ({commit['change_type']}).",
                file_path=commit["path"],
                commit_sha=commit["commit_sha"],
                properties=commit,
            )
        )
    for parent in parents:
        relevant_commits.append(
            EvidenceItem(
                evidence_id=_stable_evidence(investigation_id, "parent", parent["parent_sha"], parent["child_sha"]),
                evidence_type="commit_parent",
                node_ids=(parent["parent_sha"], parent["child_sha"]),
                relationship_path=("PARENT_OF",),
                description=f"Commit {parent['parent_sha']} is a parent of {parent['child_sha']}.",
                commit_sha=parent["parent_sha"],
                properties=parent,
            )
        )

    related_tests: list[EvidenceItem] = []
    related_groups: dict[str, list[dict[str, Any]]] = {}
    for row in related_rows:
        related_groups.setdefault(row["test_id"], []).append(row)
    for test_id, rows in sorted(related_groups.items()):
        row = rows[0]
        related_failures = [
            {
                "run_id": historical["run_id"],
                "outcome": historical["outcome"],
                "failure_message": historical.get("failure_message"),
                "traceback": historical.get("traceback"),
            }
            for historical in rows
            if historical.get("outcome") in {"failed", "error"}
        ]
        related_properties = dict(row)
        related_properties["historical_failures"] = related_failures
        related_tests.append(
            EvidenceItem(
                evidence_id=_stable_evidence(investigation_id, "related_test", test_id),
                evidence_type="related_test",
                node_ids=(test_id, row["shared_definition_id"]),
                relationship_path=("EXERCISES",),
                description=f"Related test shares exercised definition {row['shared_definition_name']} and latest outcome is {row.get('outcome') or 'unknown'}; historical failures={len(related_failures)}.",
                file_path=row.get("source_file"),
                properties=related_properties,
            )
        )

    historical_failures = tuple(
        EvidenceItem(
            evidence_id=_stable_evidence(investigation_id, "historical_failure", row["result_id"]),
            evidence_type="historical_failure",
            node_ids=(row["run_id"], row["result_id"], test["test_id"]),
            relationship_path=("INCLUDES", "FOR_TEST"),
            description=f"Test had a {row['outcome']} result in run {row['run_id']}.",
            properties=row,
        )
        for row in historical_rows
    )

    evidence_paths: list[EvidencePath] = []
    for definition in definitions:
        evidence_paths.append(_path(investigation_id, (test["test_id"], definition["definition_id"]), ("EXERCISES",), "Failed test to exercised definition."))
    for call in calls:
        evidence_paths.append(_path(investigation_id, (call["source_id"], call["target_id"]), ("CALLS",), "Exercised definition to called target."))
    for file in files:
        for definition in definitions:
            if definition.get("relative_path") == file.get("relative_path"):
                evidence_paths.append(_path(investigation_id, (file["file_id"], definition["definition_id"]), ("DEFINES",), "File defines exercised definition."))
    for commit in commits:
        evidence_paths.append(_path(investigation_id, tuple(node_id for node_id in (commit["commit_sha"], commit.get("target_id")) if node_id), ("CHANGED",), "Commit changed a relevant file."))

    unknowns: list[str] = []
    warnings: list[str] = []
    if not definitions:
        unknowns.append("The test has no EXERCISES mapping to an existing Function or Class.")
    if not calls:
        unknowns.append("No CALLS path was found from the exercised definitions within the requested depth.")
    if not commits:
        unknowns.append("No relevant CHANGED commit was found for the connected source files.")
    if any(row.get("reference_type") for row in calls):
        unknowns.append("Some call targets remain unresolved references; no target function was invented.")
    if len(related_rows) >= result_limit:
        warnings.append("Related-test results reached the configured result limit.")

    return InvestigationResult(
        investigation_id=investigation_id,
        target_test=test,
        selected_run=selected,
        failure_summary={
            "outcome": selected["outcome"],
            "message": selected.get("failure_message"),
            "traceback": selected.get("traceback"),
            "duration_seconds": selected.get("duration_seconds"),
        },
        direct_facts=tuple(direct_facts),
        code_dependencies=tuple(code_dependencies),
        related_tests=tuple(related_tests),
        relevant_commits=tuple(relevant_commits),
        historical_failures=historical_failures,
        evidence_paths=tuple(evidence_paths),
        unknowns=tuple(sorted(set(unknowns))),
        warnings=tuple(sorted(set(warnings))),
    )


def investigation_json(result: InvestigationResult) -> str:
    """Serialize an investigation result with deterministic key ordering."""
    return json.dumps(result.to_dict(), indent=2, sort_keys=True)

