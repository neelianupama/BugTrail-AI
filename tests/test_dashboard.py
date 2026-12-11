"""Streamlit-independent dashboard service and graph presentation tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.bugtrail_ai.agent_models import AgentReport, AgentRunResult, RootCauseHypothesis, VerifiedFact
from src.bugtrail_ai.dashboard_graph import build_investigation_graph, render_graph_html
from src.bugtrail_ai.dashboard_service import ingest_repository, investigation_markdown, repository_overview
from src.bugtrail_ai.investigation_models import EvidenceItem, EvidencePath, InvestigationResult


class DashboardTest(unittest.TestCase):
    def _result(self) -> InvestigationResult:
        return InvestigationResult(
            investigation_id="investigation:dashboard",
            target_test={"test_id": "test:1", "identity": "tests/test.py::test_failure", "source_file": "tests/test.py"},
            selected_run={"run_node_id": "run:1", "run_id": "run-1", "result_id": "result:1", "outcome": "failed"},
            failure_summary={"outcome": "failed", "message": "failure"},
            direct_facts=(),
            code_dependencies=(EvidenceItem("e:fn", "exercised_definition", ("test:1", "fn:1"), ("EXERCISES",), "Test exercises validate", "src/payments.py", properties={"entity_type": "Function", "name": "validate_payment"}),),
            related_tests=(),
            relevant_commits=(EvidenceItem("e:commit", "commit_change", ("sha:1", "file:1"), ("CHANGED",), "Commit changed src/payments.py", "src/payments.py", "sha:1", {"path": "src/payments.py", "commit_sha": "sha:1"}),),
            historical_failures=(),
            evidence_paths=(EvidencePath("p:1", ("test:1", "fn:1"), ("EXERCISES",), "test exercises function"), EvidencePath("p:2", ("sha:1", "file:1"), ("CHANGED",), "commit changed file")),
            unknowns=(),
            warnings=(),
        )

    def test_graph_construction_and_export_are_deterministic(self) -> None:
        result = self._result()
        graph = build_investigation_graph(result)
        repeat = build_investigation_graph(result)
        self.assertEqual(graph, repeat)
        self.assertIn({"source": "test:1", "target": "fn:1", "relationship": "EXERCISES"}, graph["edges"])
        self.assertIn({"source": "sha:1", "target": "file:1", "relationship": "CHANGED"}, graph["edges"])
        html = render_graph_html(graph)
        self.assertIn("EXERCISES", html)
        self.assertIn("validate_payment", html)

        agent = AgentRunResult(
            "completed",
            result.to_dict(),
            AgentReport(
                result.investigation_id,
                "A bounded summary.",
                (VerifiedFact("The test failed.", ("e:fn",)),),
                (RootCauseHypothesis("A dependency may be involved.", "low", ("e:fn",), (), "Evidence is incomplete."),),
                ("Environment issue",),
                ("Reproduce locally",),
                ("Runtime values",),
                "low",
                ("Static evidence only",),
            ),
        )
        markdown = investigation_markdown(result, agent)
        self.assertIn("e:fn", markdown)
        self.assertIn("Root-cause hypotheses", markdown)
        self.assertEqual(json.loads(json.dumps(result.to_dict()))["investigation_id"], result.investigation_id)

    def test_repository_ingestion_service_uses_isolated_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "dashboard.rl"
            operation = ingest_repository(Path("sample_repository"), database)
            counts = repository_overview(database, Path("sample_repository"))
            self.assertEqual(len(operation.analysis.files), 5)
            self.assertEqual(counts["Repository"], 1)
            self.assertEqual(counts["File"], 5)


if __name__ == "__main__":
    unittest.main()

