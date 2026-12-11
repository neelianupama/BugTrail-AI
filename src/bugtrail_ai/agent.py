"""Evidence-grounded LLM investigation workflow."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .agent_models import AgentReport, AgentRunResult, CONFIDENCE_LEVELS, RootCauseHypothesis, VerifiedFact
from .agent_prompt import SYSTEM_PROMPT, build_evidence_context, build_user_prompt
from .investigation import investigate_test
from .llm import LLMClient, LLMError, create_llm_client_from_env


class AgentResponseError(ValueError):
    """Raised when an LLM response cannot be safely validated."""


def _json_object(text: str) -> dict[str, Any]:
    candidate = text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        candidate = fence.group(1)
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise AgentResponseError("LLM response was not valid JSON") from exc
    if not isinstance(value, dict):
        raise AgentResponseError("LLM response JSON must be an object")
    return value


def _required_string(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AgentResponseError(f"Response field {key!r} must be a non-empty string")
    return value


def _string_list(payload: dict[str, Any], key: str) -> tuple[str, ...]:
    value = payload.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise AgentResponseError(f"Response field {key!r} must be a list of strings")
    return tuple(value)


def _validate_evidence_ids(ids: list[Any] | tuple[Any, ...], valid_ids: set[str], field: str) -> tuple[str, ...]:
    if not isinstance(ids, (list, tuple)) or not all(isinstance(item, str) for item in ids):
        raise AgentResponseError(f"Response field {field!r} must contain string evidence IDs")
    unknown = sorted(set(ids) - valid_ids)
    if unknown:
        raise AgentResponseError(f"Response cited unknown evidence IDs in {field}: {unknown}")
    return tuple(dict.fromkeys(ids))


def parse_agent_report(response_text: str, valid_evidence_ids: set[str], investigation_id: str) -> AgentReport:
    """Strictly validate model JSON and reject unsupported evidence citations."""
    payload = _json_object(response_text)
    response_investigation_id = _required_string(payload, "investigation_id")
    if response_investigation_id != investigation_id:
        raise AgentResponseError("Response investigation_id does not match the graph investigation")
    summary = _required_string(payload, "summary")
    facts_payload = payload.get("verified_facts")
    if not isinstance(facts_payload, list):
        raise AgentResponseError("verified_facts must be a list")
    facts: list[VerifiedFact] = []
    for item in facts_payload:
        if not isinstance(item, dict):
            raise AgentResponseError("Each verified fact must be an object")
        facts.append(VerifiedFact(_required_string(item, "fact"), _validate_evidence_ids(item.get("evidence_ids", []), valid_evidence_ids, "evidence_ids")))

    hypotheses_payload = payload.get("root_cause_hypotheses")
    if not isinstance(hypotheses_payload, list):
        raise AgentResponseError("root_cause_hypotheses must be a list")
    hypotheses: list[RootCauseHypothesis] = []
    for item in hypotheses_payload:
        if not isinstance(item, dict):
            raise AgentResponseError("Each root-cause hypothesis must be an object")
        confidence = _required_string(item, "confidence").lower()
        if confidence not in CONFIDENCE_LEVELS:
            raise AgentResponseError(f"Invalid hypothesis confidence: {confidence}")
        hypotheses.append(
            RootCauseHypothesis(
                hypothesis=_required_string(item, "hypothesis"),
                confidence=confidence,
                supporting_evidence_ids=_validate_evidence_ids(item.get("supporting_evidence_ids", []), valid_evidence_ids, "supporting_evidence_ids"),
                contradicting_evidence_ids=_validate_evidence_ids(item.get("contradicting_evidence_ids", []), valid_evidence_ids, "contradicting_evidence_ids"),
                reasoning=_required_string(item, "reasoning"),
            )
        )
    overall_confidence = _required_string(payload, "overall_confidence").lower()
    if overall_confidence not in CONFIDENCE_LEVELS:
        raise AgentResponseError(f"Invalid overall_confidence: {overall_confidence}")
    return AgentReport(
        investigation_id=investigation_id,
        summary=summary,
        verified_facts=tuple(facts),
        root_cause_hypotheses=tuple(hypotheses),
        alternative_explanations=_string_list(payload, "alternative_explanations"),
        recommended_diagnostic_steps=_string_list(payload, "recommended_diagnostic_steps"),
        missing_information=_string_list(payload, "missing_information"),
        overall_confidence=overall_confidence,
        limitations=_string_list(payload, "limitations"),
    )


def _all_evidence_ids(graph_result: Any) -> set[str]:
    source = graph_result.to_dict()
    evidence_ids: set[str] = set()
    for category in ("direct_facts", "code_dependencies", "related_tests", "relevant_commits", "historical_failures", "evidence_paths"):
        for item in source.get(category, []):
            if "evidence_id" in item:
                evidence_ids.add(item["evidence_id"])
            if "path_id" in item:
                evidence_ids.add(item["path_id"])
    return evidence_ids


def run_investigation_agent(
    connection: Any,
    repository_path: Path,
    test_identifier: str,
    run_id: str | None = None,
    traversal_depth: int = 2,
    result_limit: int = 100,
    client: LLMClient | None = None,
    max_context_chars: int = 50_000,
    max_evidence_items: int = 300,
) -> AgentRunResult:
    """Retrieve graph evidence and optionally produce a validated LLM report."""
    graph_result = investigate_test(connection, repository_path, test_identifier, run_id, traversal_depth, result_limit)
    graph_dict = graph_result.to_dict()
    context = build_evidence_context(graph_result, max_context_chars, max_evidence_items)
    try:
        active_client = client or create_llm_client_from_env()
        response = active_client.complete(SYSTEM_PROMPT, build_user_prompt(context))
        report = parse_agent_report(response, _all_evidence_ids(graph_result), graph_result.investigation_id)
        return AgentRunResult("completed", graph_dict, report)
    except (LLMError, AgentResponseError) as exc:
        return AgentRunResult("llm_unavailable" if isinstance(exc, LLMError) else "invalid_llm_response", graph_dict, None, str(exc))

