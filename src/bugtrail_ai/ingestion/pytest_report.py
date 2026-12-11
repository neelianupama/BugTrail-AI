"""Parse pytest-compatible JUnit XML reports without executing tests."""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from .pytest_models import PytestReport, TestCaseRecord
from .parser import stable_id


class JUnitReportError(ValueError):
    """Raised when a JUnit XML report cannot be parsed safely."""


MAX_FAILURE_TEXT = 8_000
MAX_RUN_ID = 200
SECRET_PATTERNS = (
    re.compile(r"(?i)(api[_-]?key|token|password|secret|authorization)\s*([:=])\s*([^\s,;]+)"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
)


def redact_text(value: str | None, max_chars: int = MAX_FAILURE_TEXT) -> str | None:
    """Redact common credential-shaped values and cap persisted text size."""
    if value is None:
        return None
    redacted = value
    redacted = SECRET_PATTERNS[0].sub(r"\1\2[REDACTED]", redacted)
    redacted = SECRET_PATTERNS[1].sub(r"\1[REDACTED]", redacted)
    redacted = SECRET_PATTERNS[2].sub("[REDACTED_AWS_KEY]", redacted)
    return redacted[:max_chars] + ("…" if len(redacted) > max_chars else "")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _property_value(case: ET.Element, names: tuple[str, ...]) -> str | None:
    properties = next((child for child in case if _local_name(child.tag) == "properties"), None)
    if properties is None:
        return None
    for prop in properties:
        if _local_name(prop.tag) == "property" and prop.attrib.get("name") in names:
            return prop.attrib.get("value") or (prop.text or None)
    return None


def _float_or_none(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _test_function_from_node_id(node_id: str | None) -> str | None:
    if not node_id:
        return None
    final_part = node_id.split("::")[-1]
    return final_part.split("[", 1)[0] or None


def _source_file_from_node_id(node_id: str | None) -> str | None:
    if not node_id:
        return None
    return node_id.split("::", 1)[0].replace("\\", "/") or None


def _source_file_from_classname(classname: str | None) -> str | None:
    """Infer a module path only for pytest's conventional classname format."""
    if not classname:
        return None
    parts = classname.replace("\\", ".").split(".")
    if parts[-1].startswith("Test") and len(parts) > 1:
        parts = parts[:-1]
    if not parts or not all(part.isidentifier() for part in parts):
        return None
    return "/".join(parts) + ".py"


def _fallback_identity(
    suite_name: str,
    classname: str | None,
    name: str,
    source_file: str | None,
) -> str:
    raw = "\x1f".join((suite_name, classname or "", name, source_file or ""))
    return f"fallback:{hashlib.sha256(raw.encode('utf-8')).hexdigest()}"


def parse_junit_report(
    report_path: Path,
    run_id: str | None = None,
    run_timestamp_iso: str | None = None,
) -> PytestReport:
    """Parse a JUnit XML report and preserve distinct parameterized cases."""
    try:
        raw = report_path.read_bytes()
    except OSError as exc:
        raise JUnitReportError(f"Could not read report {report_path}: {exc}") from exc
    if not raw.strip():
        raise JUnitReportError(f"JUnit report is empty: {report_path}")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise JUnitReportError(f"Malformed JUnit XML in {report_path}: {exc}") from exc

    root_name = _local_name(root.tag)
    if root_name == "testsuite":
        suites = [root]
    elif root_name == "testsuites":
        suites = [child for child in root if _local_name(child.tag) == "testsuite"]
    else:
        raise JUnitReportError(f"Unsupported JUnit root element: {root_name}")

    cases: list[TestCaseRecord] = []
    for suite_index, suite in enumerate(suites):
        suite_name = suite.attrib.get("name") or f"suite-{suite_index + 1}"
        for case_index, case in enumerate(child for child in suite if _local_name(child.tag) == "testcase"):
            classname = case.attrib.get("classname") or None
            name = case.attrib.get("name") or f"testcase-{case_index + 1}"
            node_id = (
                case.attrib.get("nodeid")
                or case.attrib.get("node_id")
                or _property_value(case, ("nodeid", "node_id", "pytest_nodeid"))
            )
            source_file = case.attrib.get("file") or _source_file_from_node_id(node_id) or _source_file_from_classname(classname)
            if source_file:
                source_file = source_file.replace("\\", "/")
            test_function = _test_function_from_node_id(node_id) or name.split("[", 1)[0]
            identity = node_id or _fallback_identity(suite_name, classname, name, source_file)

            outcome = "passed"
            failure_message: str | None = None
            traceback: str | None = None
            for child in case:
                child_name = _local_name(child.tag)
                if child_name == "skipped":
                    outcome = "skipped"
                elif child_name == "failure":
                    outcome = "failed"
                    failure_message = child.attrib.get("message") or None
                    traceback = "".join(child.itertext()).strip() or None
                elif child_name == "error":
                    outcome = "error"
                    failure_message = child.attrib.get("message") or None
                    traceback = "".join(child.itertext()).strip() or None

            cases.append(
                TestCaseRecord(
                    identity=identity,
                    identity_source="pytest_nodeid" if node_id else "fallback",
                    suite_name=suite_name,
                    name=name,
                    classname=classname,
                    source_file=source_file,
                    test_function=test_function,
                    outcome=outcome,
                    duration_seconds=_float_or_none(case.attrib.get("time")),
                    failure_message=redact_text(failure_message),
                    traceback=redact_text(traceback),
                )
            )

    selected_run_id = run_id or stable_id("test_run", hashlib.sha256(raw).hexdigest())
    if len(selected_run_id) > MAX_RUN_ID:
        raise JUnitReportError("run_id is too long")
    timestamp = run_timestamp_iso or datetime.now(timezone.utc).isoformat()
    counts = {outcome: sum(case.outcome == outcome for case in cases) for outcome in ("passed", "failed", "skipped", "error")}
    return PytestReport(
        run_id=selected_run_id,
        run_timestamp_iso=timestamp,
        source_report=str(report_path),
        test_cases=tuple(cases),
        total=len(cases),
        passed=counts["passed"],
        failed=counts["failed"],
        skipped=counts["skipped"],
        errors=counts["error"],
    )

