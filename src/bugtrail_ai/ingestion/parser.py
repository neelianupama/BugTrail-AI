"""AST-based deterministic Python repository analyzer."""

from __future__ import annotations

import ast
import hashlib
import logging
from pathlib import Path, PurePosixPath
from typing import Iterable

from .models import (
    AnalysisResult,
    CallRecord,
    DefinitionRecord,
    FileRecord,
    ImportRecord,
    ModuleRecord,
    ParseError,
)

LOGGER = logging.getLogger(__name__)

DEFAULT_IGNORED_DIRECTORIES = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "htmlcov",
        "dist",
        "build",
        "*.egg-info",
        ".sample_tests",
        "sample_tests",
    }
)


def stable_id(kind: str, *parts: str) -> str:
    """Create a stable opaque identifier from canonical text components."""
    canonical = "\x1f".join((kind, *parts))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]
    return f"{kind}:{digest}"


def _relative_path(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _module_name(relative_path: str) -> str:
    path = PurePosixPath(relative_path)
    parts = list(path.parts)
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
    else:
        parts[-1] = path.stem
    return ".".join(parts)


def _attribute_target(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _attribute_target(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return None


class _FileVisitor(ast.NodeVisitor):
    def __init__(self, relative_path: str) -> None:
        self.relative_path = relative_path
        self.definitions: list[DefinitionRecord] = []
        self.imports: list[ImportRecord] = []
        self.calls: list[CallRecord] = []
        self._function_stack: list[str] = []
        self._class_stack: list[str] = []

    @property
    def current_function(self) -> str | None:
        return self._function_stack[-1] if self._function_stack else None

    @property
    def current_class(self) -> str | None:
        return self._class_stack[-1] if self._class_stack else None

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append(
                ImportRecord(
                    id=stable_id("import", self.relative_path, str(node.lineno), alias.name, alias.asname or ""),
                    relative_path=self.relative_path,
                    line=node.lineno,
                    imported_module=alias.name,
                    imported_name=None,
                    alias=alias.asname,
                    statement_kind="import",
                )
            )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = "." * node.level + (node.module or "")
        for alias in node.names:
            imported_module = module or alias.name
            self.imports.append(
                ImportRecord(
                    id=stable_id("import", self.relative_path, str(node.lineno), imported_module, alias.name, alias.asname or ""),
                    relative_path=self.relative_path,
                    line=node.lineno,
                    imported_module=imported_module,
                    imported_name=alias.name,
                    alias=alias.asname,
                    statement_kind="from",
                )
            )
        self.generic_visit(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        kind = "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function"
        if self.current_class is not None and self.current_function is None:
            kind = "async_method" if isinstance(node, ast.AsyncFunctionDef) else "method"
        qualified_parts = [*self._class_stack, *self._function_stack, node.name]
        qualified_name = ".".join(qualified_parts)
        self.definitions.append(
            DefinitionRecord(
                id=stable_id("definition", self.relative_path, qualified_name, str(node.lineno)),
                kind=kind,
                name=node.name,
                qualified_name=qualified_name,
                relative_path=self.relative_path,
                line=node.lineno,
                end_line=getattr(node, "end_lineno", None),
                enclosing_function=self.current_function,
                enclosing_class=self.current_class,
            )
        )
        self._function_stack.append(node.name)
        self.generic_visit(node)
        self._function_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qualified_parts = [*self._class_stack, *self._function_stack, node.name]
        qualified_name = ".".join(qualified_parts)
        self.definitions.append(
            DefinitionRecord(
                id=stable_id("definition", self.relative_path, qualified_name, str(node.lineno)),
                kind="class",
                name=node.name,
                qualified_name=qualified_name,
                relative_path=self.relative_path,
                line=node.lineno,
                end_line=getattr(node, "end_lineno", None),
                enclosing_function=self.current_function,
                enclosing_class=self.current_class,
            )
        )
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        target = _attribute_target(node.func)
        if target is None:
            target = ast.unparse(node.func)
        call_kind = "attribute" if isinstance(node.func, ast.Attribute) else "name"
        self.calls.append(
            CallRecord(
                id=stable_id(
                    "call",
                    self.relative_path,
                    str(node.lineno),
                    str(getattr(node, "col_offset", 0)),
                    target,
                ),
                relative_path=self.relative_path,
                line=node.lineno,
                target=target,
                call_kind=call_kind,
                enclosing_function=self.current_function,
                enclosing_class=self.current_class,
            )
        )
        self.generic_visit(node)


class PythonRepositoryAnalyzer:
    """Analyze Python source files without executing repository code."""

    def __init__(self, repository_root: Path, ignored_directories: Iterable[str] | None = None) -> None:
        self.repository_root = repository_root.resolve()
        self.ignored_directories = frozenset(DEFAULT_IGNORED_DIRECTORIES if ignored_directories is None else ignored_directories)

    def analyze(self) -> AnalysisResult:
        """Return a deterministic analysis; syntax errors are collected per file."""
        if not self.repository_root.is_dir():
            raise NotADirectoryError(self.repository_root)

        files: list[FileRecord] = []
        modules: list[ModuleRecord] = []
        definitions: list[DefinitionRecord] = []
        imports: list[ImportRecord] = []
        calls: list[CallRecord] = []
        errors: list[ParseError] = []

        for path in self._python_files():
            relative_path = _relative_path(path, self.repository_root)
            module_name = _module_name(relative_path)
            files.append(FileRecord(stable_id("file", relative_path), relative_path, module_name))
            modules.append(ModuleRecord(stable_id("module", module_name), module_name, relative_path))
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative_path)
            except (SyntaxError, UnicodeDecodeError) as exc:
                if isinstance(exc, SyntaxError):
                    errors.append(ParseError(relative_path, exc.lineno or 0, exc.offset or 0, exc.msg))
                else:
                    errors.append(ParseError(relative_path, 0, 0, str(exc)))
                LOGGER.debug("Could not parse %s: %s", relative_path, exc)
                continue
            visitor = _FileVisitor(relative_path)
            visitor.visit(tree)
            definitions.extend(visitor.definitions)
            imports.extend(visitor.imports)
            calls.extend(visitor.calls)

        return AnalysisResult(
            files=tuple(sorted(files, key=lambda record: record.relative_path)),
            modules=tuple(sorted(modules, key=lambda record: record.name)),
            definitions=tuple(sorted(definitions, key=lambda record: (record.relative_path, record.line, record.qualified_name))),
            imports=tuple(sorted(imports, key=lambda record: (record.relative_path, record.line, record.imported_module, record.imported_name or ""))),
            calls=tuple(sorted(calls, key=lambda record: (record.relative_path, record.line, record.target))),
            errors=tuple(sorted(errors, key=lambda record: (record.relative_path, record.line, record.column))),
        )

    def _python_files(self) -> list[Path]:
        paths: list[Path] = []
        for path in self.repository_root.rglob("*.py"):
            relative_parts = path.relative_to(self.repository_root).parts
            if any(self._is_ignored_directory(part) for part in relative_parts[:-1]):
                continue
            paths.append(path)
        return sorted(paths, key=lambda path: _relative_path(path, self.repository_root))

    def _is_ignored_directory(self, name: str) -> bool:
        return name in self.ignored_directories or any(
            pattern.endswith("*") and name.startswith(pattern[:-1])
            for pattern in self.ignored_directories
        )

