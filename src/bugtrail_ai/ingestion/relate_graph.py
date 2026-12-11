"""Persist a Python repository analysis in a Relate graph store."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import relate

from .models import AnalysisResult, CallRecord, DefinitionRecord, FileRecord, ImportRecord, ModuleRecord
from .parser import stable_id

LOGGER = logging.getLogger(__name__)


class GraphIngestionError(RuntimeError):
    """Raised when graph ingestion fails."""


@dataclass(frozen=True)
class GraphIngestionReport:
    repository_id: str
    node_counts: dict[str, int]
    relationship_counts: dict[str, int]

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, GraphIngestionReport):
            return NotImplemented
        return (
            self.repository_id == other.repository_id
            and self.node_counts == other.node_counts
            and self.relationship_counts == other.relationship_counts
        )


def _repository_id(repository_path: Path, identifier: str | None = None) -> str:
    if identifier:
        return stable_id("repository", identifier)
    return stable_id("repository", repository_path.resolve().as_posix())


def _node_properties(*, repository_id: str, entity_type: str, name: str, stable_id: str, **extra: Any) -> dict[str, Any]:
    props: dict[str, Any] = {
        "repository_id": repository_id,
        "entity_type": entity_type,
        "name": name,
        "stable_id": stable_id,
    }
    props.update({k: v for k, v in extra.items() if v is not None})
    return props


def _merge_node(connection: relate.Connection, label: str, properties: dict[str, Any]) -> None:
    stable = properties["stable_id"]
    set_clause = ", ".join(f"node.{key} = $props_{key}" for key in properties if key != "stable_id")
    params: dict[str, Any] = {"stable_id": stable}
    params.update({f"props_{k}": v for k, v in properties.items()})
    query = f"MERGE (node:{label} {{stable_id: $stable_id}})"
    if set_clause:
        query += f" ON CREATE SET {set_clause} ON MATCH SET {set_clause}"
    connection.execute(query, params)


def _merge_relationship(
    connection: relate.Connection,
    rel_type: str,
    from_id: str,
    to_id: str,
    relationship_id: str,
    properties: dict[str, Any],
) -> None:
    set_clause = ", ".join(f"rel.{key} = $props_{key}" for key in properties)
    params: dict[str, Any] = {
        "from_id": from_id,
        "to_id": to_id,
        "rel_id": relationship_id,
    }
    params.update({f"props_{k}": v for k, v in properties.items()})
    query = (
        f"MATCH (a {{stable_id: $from_id}}), (b {{stable_id: $to_id}}) "
        f"MERGE (a)-[rel:{rel_type} {{stable_id: $rel_id}}]->(b)"
    )
    if set_clause:
        query += f" ON CREATE SET {set_clause} ON MATCH SET {set_clause}"
    connection.execute(query, params)


def ingest_analysis(
    connection: relate.Connection,
    analysis: AnalysisResult,
    repository_path: Path,
    repository_identifier: str | None = None,
) -> GraphIngestionReport:
    """Persist a repository analysis idempotently in one explicit transaction."""
    repository_id = _repository_id(repository_path, repository_identifier)
    node_counts: dict[str, int] = {
        "Repository": 0,
        "File": 0,
        "Module": 0,
        "Function": 0,
        "Class": 0,
        "Reference": 0,
    }
    relationship_counts: dict[str, int] = {
        "CONTAINS": 0,
        "DECLARES": 0,
        "DEFINES": 0,
        "IMPORTS": 0,
        "CALLS": 0,
    }

    try:
        connection.autocommit = False

        # Repository node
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
        node_counts["Repository"] = 1

        # File and Module nodes
        for file in analysis.files:
            _merge_node(
                connection,
                "File",
                _node_properties(
                    repository_id=repository_id,
                    entity_type="File",
                    name=file.relative_path,
                    stable_id=file.id,
                    relative_path=file.relative_path,
                    module_name=file.module_name,
                ),
            )
            node_counts["File"] += 1
            _merge_relationship(
                connection,
                "CONTAINS",
                repository_id,
                file.id,
                stable_id("relationship", repository_id, "CONTAINS", file.id),
                {"repository_id": repository_id, "relationship_type": "CONTAINS"},
            )
            relationship_counts["CONTAINS"] += 1

        for module in analysis.modules:
            _merge_node(
                connection,
                "Module",
                _node_properties(
                    repository_id=repository_id,
                    entity_type="Module",
                    name=module.name,
                    stable_id=module.id,
                    relative_path=module.relative_path,
                ),
            )
            node_counts["Module"] += 1
            # Link File -> DECLARES -> Module
            file_id = stable_id("file", module.relative_path)
            _merge_relationship(
                connection,
                "DECLARES",
                file_id,
                module.id,
                stable_id("relationship", file_id, "DECLARES", module.id),
                {"repository_id": repository_id, "relationship_type": "DECLARES"},
            )
            relationship_counts["DECLARES"] += 1

        # Build lookup: qualified_name -> definition id (for CONTAINS parent lookup)
        definition_ids_by_qualified_name: dict[str, str] = {
            d.qualified_name: d.id for d in analysis.definitions
        }

        # Definition nodes (Function / Class)
        for definition in analysis.definitions:
            label = "Class" if definition.kind == "class" else "Function"
            _merge_node(
                connection,
                label,
                _node_properties(
                    repository_id=repository_id,
                    entity_type=label,
                    name=definition.name,
                    stable_id=definition.id,
                    qualified_name=definition.qualified_name,
                    relative_path=definition.relative_path,
                    line=definition.line,
                    end_line=definition.end_line,
                    definition_kind=definition.kind,
                    enclosing_function=definition.enclosing_function,
                    enclosing_class=definition.enclosing_class,
                ),
            )
            node_counts[label] += 1
            file_id = stable_id("file", definition.relative_path)
            _merge_relationship(
                connection,
                "DEFINES",
                file_id,
                definition.id,
                stable_id("relationship", file_id, "DEFINES", definition.id),
                {"repository_id": repository_id, "relationship_type": "DEFINES"},
            )
            relationship_counts["DEFINES"] += 1
            # CONTAINS: enclosing class directly contains its immediate methods/nested classes
            if definition.enclosing_class and not definition.enclosing_function:
                parent_id = definition_ids_by_qualified_name.get(definition.enclosing_class)
                if parent_id:
                    _merge_relationship(
                        connection,
                        "CONTAINS",
                        parent_id,
                        definition.id,
                        stable_id("relationship", parent_id, "CONTAINS", definition.id),
                        {"repository_id": repository_id, "relationship_type": "CONTAINS"},
                    )
                    relationship_counts["CONTAINS"] += 1

        # Import relationships: File -[IMPORTS]-> Module
        for imp in analysis.imports:
            module_id = stable_id("module", imp.imported_module)
            # Ensure the target module node exists (may be external)
            _merge_node(
                connection,
                "Module",
                _node_properties(
                    repository_id=repository_id,
                    entity_type="Module",
                    name=imp.imported_module,
                    stable_id=module_id,
                    relative_path="",
                ),
            )
            file_id = stable_id("file", imp.relative_path)
            rel_id = stable_id("relationship", file_id, "IMPORTS", module_id, str(imp.line), imp.imported_name or "")
            _merge_relationship(
                connection,
                "IMPORTS",
                file_id,
                module_id,
                rel_id,
                {
                    "repository_id": repository_id,
                    "relationship_type": "IMPORTS",
                    "imported_symbol": imp.imported_name,
                    "alias": imp.alias,
                    "line": imp.line,
                    "statement_kind": imp.statement_kind,
                },
            )
            relationship_counts["IMPORTS"] += 1

        # Call relationships: Function -[CALLS]-> Function or Reference
        definition_ids_by_qualified: dict[str, str] = {
            d.qualified_name: d.id for d in analysis.definitions
        }
        definition_ids_by_name: dict[str, str] = {}
        for d in analysis.definitions:
            definition_ids_by_name.setdefault(d.name, d.id)

        for call in analysis.calls:
            # Find the enclosing function definition as the source
            if call.enclosing_function:
                source_qualified = (
                    f"{call.enclosing_class}.{call.enclosing_function}"
                    if call.enclosing_class
                    else call.enclosing_function
                )
                source_id = definition_ids_by_qualified.get(source_qualified) or definition_ids_by_name.get(call.enclosing_function)
            elif call.enclosing_class:
                source_id = definition_ids_by_qualified.get(call.enclosing_class) or definition_ids_by_name.get(call.enclosing_class)
            else:
                source_id = stable_id("file", call.relative_path)

            if source_id is None:
                continue

            # Resolve target: only resolve direct name calls, not attribute calls
            is_attribute_call = call.call_kind == "attribute" or "." in call.target
            if is_attribute_call:
                target_id = None
            else:
                target_id = definition_ids_by_qualified.get(call.target) or definition_ids_by_name.get(call.target)

            if target_id is None:
                # Create an unresolved Reference node
                target_id = stable_id("reference", call.relative_path, str(call.line), call.target)
                _merge_node(
                    connection,
                    "Reference",
                    _node_properties(
                        repository_id=repository_id,
                        entity_type="Reference",
                        name=call.target,
                        stable_id=target_id,
                        target=call.target,
                        reference_type="unresolved",
                        relative_path=call.relative_path,
                        line=call.line,
                    ),
                )
                node_counts["Reference"] += 1

            rel_id = stable_id("relationship", source_id, "CALLS", target_id, str(call.line))
            _merge_relationship(
                connection,
                "CALLS",
                source_id,
                target_id,
                rel_id,
                {
                    "repository_id": repository_id,
                    "relationship_type": "CALLS",
                    "call_kind": call.call_kind,
                    "line": call.line,
                },
            )
            relationship_counts["CALLS"] += 1

        connection.commit()
    except Exception as exc:
        try:
            connection.rollback()
        except Exception:
            LOGGER.exception("Failed to roll back graph ingestion")
        raise GraphIngestionError(f"Failed to ingest analysis: {exc}") from exc
    finally:
        connection.autocommit = True

    return GraphIngestionReport(
        repository_id=repository_id,
        node_counts={k: v for k, v in node_counts.items() if v > 0},
        relationship_counts={k: v for k, v in relationship_counts.items() if v > 0},
    )


def repository_summary(connection: relate.Connection, repository_id: str) -> dict[str, Any]:
    """Return a summary of node counts for a repository."""
    rows = connection.execute(
        """
        MATCH (node)
        WHERE node.repository_id = $repository_id
        RETURN node.entity_type AS entity_type, count(*) AS count
        ORDER BY entity_type
        """,
        {"repository_id": repository_id},
    ).fetchall()
    counts = {row["entity_type"]: row["count"] for row in rows}
    return {
        "file_count": counts.get("File", 0),
        "function_count": counts.get("Function", 0),
        "class_count": counts.get("Class", 0),
        "module_count": counts.get("Module", 0),
        "node_counts": counts,
    }


def definitions_in_file(connection: relate.Connection, file_id: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        MATCH (file:File {stable_id: $file_id})-[:DEFINES]->(definition)
        RETURN definition.stable_id AS id,
               definition.name AS name,
               definition.qualified_name AS qualified_name,
               definition.entity_type AS entity_type,
               definition.line AS line,
               definition.definition_kind AS definition_kind
        ORDER BY definition.line, definition.qualified_name
        """,
        {"file_id": file_id},
    ).fetchall()
    return [row.data() for row in rows]


def imports_for_file(connection: relate.Connection, file_id: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        MATCH (file:File {stable_id: $file_id})-[rel:IMPORTS]->(module:Module)
        RETURN module.stable_id AS module_id,
               module.name AS module,
               rel.imported_symbol AS imported_symbol,
               rel.alias AS alias,
               rel.line AS line
        ORDER BY rel.line, module.name
        """,
        {"file_id": file_id},
    ).fetchall()
    return [row.data() for row in rows]


def calls_for_function(connection: relate.Connection, function_id: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        MATCH (source {stable_id: $function_id})-[rel:CALLS]->(target)
        RETURN target.stable_id AS target_id,
               target.name AS target,
               target.entity_type AS entity_type,
               rel.line AS line,
               rel.call_kind AS call_kind
        ORDER BY rel.line, target.name
        """,
        {"function_id": function_id},
    ).fetchall()
    return [row.data() for row in rows]


def functions_in_module(connection: relate.Connection, module_id: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        MATCH (module:Module {stable_id: $module_id})<-[:DECLARES]-(file:File)-[:DEFINES]->(definition)
        WHERE definition.entity_type IN ['Function', 'Class', 'method', 'async_function', 'async_method']
           OR definition.definition_kind IN ['function', 'method', 'async_function', 'async_method', 'class']
        RETURN definition.stable_id AS id,
               definition.name AS name,
               definition.qualified_name AS qualified_name,
               definition.entity_type AS entity_type,
               definition.line AS line
        ORDER BY definition.line, definition.qualified_name
        """,
        {"module_id": module_id},
    ).fetchall()
    return [row.data() for row in rows]
