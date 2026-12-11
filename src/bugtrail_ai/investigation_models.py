"""JSON-serializable models for deterministic BugTrail investigations."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class EvidenceItem:
    evidence_id: str
    evidence_type: str
    node_ids: tuple[str, ...]
    relationship_path: tuple[str, ...]
    description: str
    file_path: str | None = None
    commit_sha: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EvidencePath:
    path_id: str
    node_ids: tuple[str, ...]
    relationships: tuple[str, ...]
    description: str


@dataclass(frozen=True)
class InvestigationResult:
    investigation_id: str
    target_test: dict[str, Any]
    selected_run: dict[str, Any]
    failure_summary: dict[str, Any]
    direct_facts: tuple[EvidenceItem, ...]
    code_dependencies: tuple[EvidenceItem, ...]
    related_tests: tuple[EvidenceItem, ...]
    relevant_commits: tuple[EvidenceItem, ...]
    historical_failures: tuple[EvidenceItem, ...]
    evidence_paths: tuple[EvidencePath, ...]
    unknowns: tuple[str, ...]
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

