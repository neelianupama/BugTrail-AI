"""Unit tests for deterministic Python repository ingestion."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.bugtrail_ai.ingestion import PythonRepositoryAnalyzer


class IngestionTest(unittest.TestCase):
    def test_sample_repository_extracts_structure_and_errors(self) -> None:
        result = PythonRepositoryAnalyzer(Path("sample_repository")).analyze()
        paths = {record.relative_path for record in result.files}
        self.assertEqual(paths, {"app.py", "broken.py", "models.py", "payments.py", "utils.py"})
        self.assertTrue(any(record.imported_module == "payments" for record in result.imports))
        self.assertTrue(any(record.imported_module == "models" for record in result.imports))
        self.assertTrue(any(record.target == "payment.is_valid" for record in result.calls))
        self.assertTrue(any(record.qualified_name == "Payment.is_valid" for record in result.definitions))
        nested = next(
            record for record in result.definitions
            if record.qualified_name == "Payment.is_valid.has_positive_amount"
        )
        self.assertEqual(nested.kind, "function")
        self.assertEqual(nested.enclosing_function, "is_valid")
        self.assertEqual(nested.enclosing_class, "Payment")
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(result.errors[0].relative_path, "broken.py")

    def test_ignored_directories_are_not_scanned(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "main.py").write_text("import visible\n", encoding="utf-8")
            for ignored in (".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache"):
                ignored_path = root / ignored
                ignored_path.mkdir()
                (ignored_path / "ignored.py").write_text("def ignored(): pass\n", encoding="utf-8")
            result = PythonRepositoryAnalyzer(root).analyze()
            self.assertEqual([record.relative_path for record in result.files], ["main.py"])

    def test_identifiers_and_output_are_stable(self) -> None:
        root = Path("sample_repository")
        first = PythonRepositoryAnalyzer(root).analyze().to_dict()
        second = PythonRepositoryAnalyzer(root).analyze().to_dict()
        self.assertEqual(first, second)
        self.assertEqual(len({record["id"] for record in first["files"]}), len(first["files"]))
        self.assertEqual(len({record["id"] for record in first["definitions"]}), len(first["definitions"]))


if __name__ == "__main__":
    unittest.main()

