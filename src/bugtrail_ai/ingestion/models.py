"""Typed, serializable records produced by repository ingestion."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class FileRecord:
    id: str
    relative_path: str
    module_name: str


@dataclass(frozen=True)
class ModuleRecord:
    id: str
    name: str
    relative_path: str


@dataclass(frozen=True)
class DefinitionRecord:
    id: str
    kind: str
    name: str
    qualified_name: str
    relative_path: str
    line: int
    end_line: int | None
    enclosing_function: str | None
    enclosing_class: str | None


@dataclass(frozen=True)
class ImportRecord:
    id: str
    relative_path: str
    line: int
    imported_module: str
    imported_name: str | None
    alias: str | None
    statement_kind: str


@dataclass(frozen=True)
class CallRecord:
    id: str
    relative_path: str
    line: int
    target: str
    call_kind: str
    enclosing_function: str | None
    enclosing_class: str | None


@dataclass(frozen=True)
class ParseError:
    relative_path: str
    line: int
    column: int
    message: str


@dataclass(frozen=True)
class AnalysisResult:
    files: tuple[FileRecord, ...]
    modules: tuple[ModuleRecord, ...]
    definitions: tuple[DefinitionRecord, ...]
    imports: tuple[ImportRecord, ...]
    calls: tuple[CallRecord, ...]
    errors: tuple[ParseError, ...]

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly representation in deterministic order."""
        return asdict(self)

