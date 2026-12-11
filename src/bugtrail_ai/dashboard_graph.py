"""Investigation subgraph construction and dependency-free SVG rendering."""

from __future__ import annotations

import html
from typing import Any

from .investigation_models import InvestigationResult


NODE_COLORS = {
    "Test": "#2563eb",
    "TestRun": "#7c3aed",
    "TestResult": "#dc2626",
    "Function": "#059669",
    "Class": "#0891b2",
    "File": "#d97706",
    "Module": "#b45309",
    "Commit": "#9333ea",
    "Reference": "#e11d48",
    "Unknown": "#64748b",
}


def build_investigation_graph(result: InvestigationResult) -> dict[str, Any]:
    nodes: dict[str, dict[str, Any]] = {}
    edges: set[tuple[str, str, str]] = set()

    def add_node(node_id: str | None, node_type: str, label: str, properties: dict[str, Any] | None = None) -> None:
        if not node_id:
            return
        existing = nodes.setdefault(node_id, {"id": node_id, "type": node_type, "label": label, "properties": {}})
        if existing["type"] == "Unknown" and node_type != "Unknown":
            existing["type"] = node_type
        if label and existing["label"] == node_id:
            existing["label"] = label
        if properties:
            existing["properties"].update(properties)

    add_node(result.target_test.get("test_id") or result.target_test.get("stable_id"), "Test", result.target_test.get("identity") or result.target_test.get("name", "Test"), result.target_test)
    add_node(result.selected_run.get("run_node_id"), "TestRun", result.selected_run.get("run_id", "TestRun"), result.selected_run)
    add_node(result.selected_run.get("result_id"), "TestResult", result.selected_run.get("outcome", "TestResult"), result.selected_run)
    for item in result.direct_facts + result.code_dependencies + result.related_tests + result.relevant_commits + result.historical_failures:
        properties = item.properties
        for index, node_id in enumerate(item.node_ids):
            if item.evidence_type in {"exercised_definition", "call", "unresolved_call"} and index == 0:
                node_type = "Function"
                label = properties.get("source_name", properties.get("name", node_id))
            elif item.evidence_type in {"exercised_definition"} and index == 1:
                node_type = properties.get("entity_type", "Function")
                label = properties.get("qualified_name") or properties.get("name", node_id)
            elif item.evidence_type in {"call", "unresolved_call"} and index == 1:
                node_type = "Reference" if item.evidence_type == "unresolved_call" else "Function"
                label = properties.get("target_name") or properties.get("unresolved_target") or properties.get("name", node_id)
            elif item.evidence_type == "definition_file" or (item.evidence_type == "import" and index == 0):
                node_type = "File"
                label = properties.get("relative_path", node_id)
            elif item.evidence_type == "import" and index == 1:
                node_type = "Module"
                label = properties.get("module", node_id)
            elif item.evidence_type == "commit_change" and index == 0:
                node_type = "Commit"
                label = (properties.get("commit_sha") or node_id)[:16]
            elif item.evidence_type == "commit_change" and index == 1:
                node_type = "File"
                label = properties.get("path", node_id)
            elif item.evidence_type == "commit_parent" and index == 0:
                node_type = "Commit"
                label = (properties.get("parent_sha") or node_id)[:16]
            elif item.evidence_type == "commit_parent" and index == 1:
                node_type = "Commit"
                label = (properties.get("child_sha") or node_id)[:16]
            elif item.evidence_type == "related_test" and index == 0:
                node_type = "Test"
                label = properties.get("identity", node_id)
            elif item.evidence_type == "related_test" and index == 1:
                node_type = "Function"
                label = properties.get("shared_definition_name", node_id)
            elif item.evidence_type == "historical_failure":
                node_type = "TestRun" if index == 0 else "TestResult" if index == 1 else "Test"
                label = properties.get("run_id", properties.get("outcome", node_id))
            else:
                node_type = properties.get("entity_type", "Unknown")
                label = properties.get("qualified_name") or properties.get("name") or properties.get("target", node_id)
            add_node(node_id, node_type, str(label), properties)
        if len(item.node_ids) >= 2 and item.relationship_path:
            for left, right, relationship in zip(item.node_ids, item.node_ids[1:], item.relationship_path):
                edges.add((left, right, relationship))
    for path in result.evidence_paths:
        for left, right, relationship in zip(path.node_ids, path.node_ids[1:], path.relationships):
            edges.add((left, right, relationship))
            add_node(left, "Unknown", left, {})
            add_node(right, "Unknown", right, {})
    return {"nodes": list(nodes.values()), "edges": [{"source": s, "target": t, "relationship": r} for s, t, r in sorted(edges)]}


def render_graph_html(graph: dict[str, Any], height: int = 600) -> str:
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    width = 1100
    columns = max(1, min(5, len(nodes)))
    positions: dict[str, tuple[int, int]] = {}
    for index, node in enumerate(nodes):
        column = index % columns
        row = index // columns
        positions[node["id"]] = (100 + column * (width - 180) // max(columns - 1, 1), 70 + row * 95)
    svg_height = max(height - 30, 220, 100 + ((len(nodes) + columns - 1) // columns) * 95)
    lines = []
    for edge in edges:
        if edge["source"] not in positions or edge["target"] not in positions:
            continue
        x1, y1 = positions[edge["source"]]
        x2, y2 = positions[edge["target"]]
        lines.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#94a3b8" stroke-width="1.5" marker-end="url(#arrow)" />')
        lines.append(f'<text x="{(x1+x2)//2}" y="{(y1+y2)//2 - 5}" fill="#475569" font-size="10" font-weight="bold">{html.escape(edge["relationship"])}</text>')
    cards = []
    for node in nodes:
        x, y = positions[node["id"]]
        color = NODE_COLORS.get(node["type"], NODE_COLORS["Unknown"])
        label = html.escape(str(node["label"])[:42])
        title = html.escape(str(node.get("properties", {}))[:1000])
        cards.append(f'<g><title>{title}</title><rect x="{x-78}" y="{y-25}" width="156" height="50" rx="8" fill="#ffffff" stroke="{color}" stroke-width="2"/><text x="{x-70}" y="{y-4}" fill="{color}" font-size="10" font-weight="bold">{html.escape(node["type"])}</text><text x="{x-70}" y="{y+13}" fill="#1e293b" font-size="11">{label}</text></g>')
    legend = " ".join(f'<span style="color:{color};margin-right:12px">● {kind}</span>' for kind, color in NODE_COLORS.items() if any(node["type"] == kind for node in nodes))
    return f'''<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:10px;color:#1e293b;font-family:Arial,sans-serif"><div style="font-size:12px;margin:0 0 8px">{legend}</div><svg viewBox="0 0 {width} {svg_height}" width="100%" height="{height}" role="img"><defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto"><path d="M0,0 L0,6 L7,3 z" fill="#94a3b8"/></marker></defs>{''.join(lines)}{''.join(cards)}</svg></div>'''

