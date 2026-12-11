"""Validated structured output models for the BugTrail investigation agent."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


CONFIDENCE_LEVELS = frozenset({"low", "medium", "high"})


@dataclass(frozen=True)
class VerifiedFact:
    fact: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class RootCauseHypothesis:
    hypothesis: str
    confidence: str
    supporting_evidence_ids: tuple[str, ...]
    contradicting_evidence_ids: tuple[str, ...]
    reasoning: str


@dataclass(frozen=True)
class AgentReport:
    investigation_id: str
    summary: str
    verified_facts: tuple[VerifiedFact, ...]
    root_cause_hypotheses: tuple[RootCauseHypothesis, ...]
    alternative_explanations: tuple[str, ...]
    recommended_diagnostic_steps: tuple[str, ...]
    missing_information: tuple[str, ...]
    overall_confidence: str
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AgentRunResult:
    status: str
    graph_evidence: dict[str, Any]
    report: AgentReport | None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        return result

