"""Explicit, bounded pytest execution."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from .pytest_models import PytestExecutionResult
from .pytest_report import redact_text


def run_pytest(
    repository_path: Path,
    report_path: Path,
    timeout_seconds: float,
    python_executable: str = sys.executable,
) -> PytestExecutionResult:
    """Run pytest only when explicitly called by the user or CLI."""
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be greater than zero")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    command = [python_executable, "-m", "pytest", "--junitxml", str(report_path)]
    try:
        completed = subprocess.run(
            command,
            cwd=repository_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        output = redact_text(completed.stdout or "", max_chars=20_000) or ""
        missing = "No module named pytest" in output or "No module named 'pytest'" in output
        return PytestExecutionResult(
            report_path=str(report_path),
            exit_code=completed.returncode,
            timed_out=False,
            interrupted=False,
            output=output,
            error="pytest is not installed in the selected Python environment" if missing else None,
        )
    except subprocess.TimeoutExpired as exc:
        partial = exc.output.decode("utf-8", errors="replace") if isinstance(exc.output, bytes) else (exc.output or "")
        return PytestExecutionResult(
            report_path=str(report_path),
            exit_code=None,
            timed_out=True,
            interrupted=False,
            output=redact_text(partial, max_chars=20_000) or "",
            error=f"pytest timed out after {timeout_seconds} seconds",
        )
    except KeyboardInterrupt:
        return PytestExecutionResult(
            report_path=str(report_path),
            exit_code=None,
            timed_out=False,
            interrupted=True,
            output="",
            error="pytest execution was interrupted",
        )
    except FileNotFoundError as exc:
        return PytestExecutionResult(
            report_path=str(report_path),
            exit_code=None,
            timed_out=False,
            interrupted=False,
            output="",
            error=f"Python executable was not found: {exc}",
        )

