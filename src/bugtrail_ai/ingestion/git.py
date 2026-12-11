"""Deterministic Git history extraction using the Git executable."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


class GitAnalyzerError(RuntimeError):
    """Raised for an invalid Git analyzer request."""


@dataclass(frozen=True)
class GitFileChange:
    path: str
    change_type: str
    old_path: str | None
    added_lines: int | None
    deleted_lines: int | None


@dataclass(frozen=True)
class GitCommit:
    sha: str
    message: str
    author_name: str | None
    author_email: str | None
    timestamp: int
    timestamp_iso: str
    parents: tuple[str, ...]
    changed_files: tuple[GitFileChange, ...]


@dataclass(frozen=True)
class GitHistory:
    repository_path: str
    commits: tuple[GitCommit, ...]
    errors: tuple[str, ...]


def _run_git(repository_root: Path, arguments: list[str]) -> bytes:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repository_root), *arguments],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        raise GitAnalyzerError("Git executable was not found on PATH") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", errors="replace").strip()
        raise GitAnalyzerError(detail or "Git command failed") from exc
    return completed.stdout


def _parse_numstat(raw: bytes) -> list[tuple[int | None, int | None, str, str | None]]:
    tokens = raw.split(b"\0")
    records: list[tuple[int | None, int | None, str, str | None]] = []
    index = 0
    while index < len(tokens) and tokens[index]:
        fields = tokens[index].decode("utf-8", errors="replace").split("\t", 2)
        if len(fields) != 3:
            index += 1
            continue
        added = None if fields[0] == "-" else int(fields[0])
        deleted = None if fields[1] == "-" else int(fields[1])
        path = fields[2]
        index += 1
        records.append((added, deleted, path, None))
    return records


def _parse_name_status(raw: bytes) -> list[tuple[str, str, str | None]]:
    tokens = raw.split(b"\0")
    records: list[tuple[str, str, str | None]] = []
    index = 0
    while index < len(tokens) and tokens[index]:
        status = tokens[index].decode("utf-8", errors="replace")
        index += 1
        if index >= len(tokens):
            break
        first_path = tokens[index].decode("utf-8", errors="replace")
        index += 1
        old_path = None
        if status.startswith(("R", "C")) and index < len(tokens):
            old_path = first_path
            first_path = tokens[index].decode("utf-8", errors="replace")
            index += 1
        change_type = {
            "A": "added",
            "M": "modified",
            "D": "deleted",
        }.get(status[:1], "renamed" if status.startswith("R") else "copied" if status.startswith("C") else "modified")
        records.append((change_type, first_path, old_path))
    return records


def _extract_changes(repository_root: Path, sha: str) -> tuple[GitFileChange, ...]:
    status = _parse_name_status(
        _run_git(repository_root, ["diff-tree", "--root", "--no-commit-id", "-r", "-z", "-M", "-C", "--name-status", sha])
    )
    numstat = _parse_numstat(
        _run_git(repository_root, ["diff-tree", "--root", "--no-commit-id", "-r", "-z", "-M", "-C", "--numstat", sha])
    )
    changes: list[GitFileChange] = []
    for index, (change_type, path, old_path) in enumerate(status):
        added, deleted, numstat_path, numstat_old_path = numstat[index] if index < len(numstat) else (None, None, path, old_path)
        changes.append(
            GitFileChange(
                path=path,
                change_type=change_type,
                old_path=old_path or numstat_old_path,
                added_lines=added,
                deleted_lines=deleted,
            )
        )
    return tuple(changes)


class GitRepositoryAnalyzer:
    """Extract a bounded Git history without reading or storing credentials."""

    def __init__(self, repository_root: Path, history_limit: int = 100) -> None:
        if history_limit < 1:
            raise ValueError("history_limit must be at least 1")
        self.repository_root = repository_root.resolve()
        self.history_limit = history_limit

    def analyze(self) -> GitHistory:
        if not self.repository_root.is_dir():
            raise GitAnalyzerError(f"Repository directory does not exist: {self.repository_root}")
        try:
            _run_git(self.repository_root, ["rev-parse", "--is-inside-work-tree"])
        except GitAnalyzerError as exc:
            return GitHistory(str(self.repository_root), (), (str(exc),))

        try:
            raw_log = _run_git(
                self.repository_root,
                [
                    "log",
                    f"--max-count={self.history_limit}",
                    "--format=%H%x00%P%x00%an%x00%ae%x00%at%x00%B%x1e",
                ],
            )
        except GitAnalyzerError as exc:
            return GitHistory(str(self.repository_root), (), (str(exc),))

        commits: list[GitCommit] = []
        errors: list[str] = []
        for raw_commit in raw_log.split(b"\x1e"):
            if not raw_commit.strip(b"\0\n"):
                continue
            fields = raw_commit.lstrip(b"\n").rstrip(b"\n").split(b"\0", 5)
            if len(fields) != 6:
                errors.append("Git returned an unreadable commit record")
                continue
            sha = fields[0].decode("ascii", errors="replace")
            parents = tuple(fields[1].decode("ascii", errors="replace").split())
            author_name = fields[2].decode("utf-8", errors="replace") or None
            author_email = fields[3].decode("utf-8", errors="replace") or None
            timestamp = int(fields[4].decode("ascii"))
            message = fields[5].decode("utf-8", errors="replace").rstrip("\n")
            try:
                changes = _extract_changes(self.repository_root, sha)
            except (GitAnalyzerError, ValueError) as exc:
                errors.append(f"{sha}: could not extract changed files: {exc}")
                changes = ()
            commits.append(
                GitCommit(
                    sha=sha,
                    message=message,
                    author_name=author_name,
                    author_email=author_email,
                    timestamp=timestamp,
                    timestamp_iso=datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(),
                    parents=parents,
                    changed_files=changes,
                )
            )
        return GitHistory(str(self.repository_root), tuple(commits), tuple(errors))

