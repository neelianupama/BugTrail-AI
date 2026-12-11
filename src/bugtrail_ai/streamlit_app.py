"""BugTrail AI Streamlit dashboard."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_project_root = Path(__file__).resolve().parents[2]
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

try:
    from dotenv import load_dotenv
    load_dotenv(_project_root / ".env", override=False)
except ModuleNotFoundError:
    pass

try:
    import streamlit as st
    import streamlit.components.v1 as components
except ModuleNotFoundError:
    st = None
    components = None

from src.bugtrail_ai.agent_models import AgentRunResult
from src.bugtrail_ai.dashboard_graph import build_investigation_graph, render_graph_html
from src.bugtrail_ai.dashboard_service import (
    analyze_with_ai,
    execute_and_ingest_pytest,
    failed_tests,
    ingest_git,
    ingest_report,
    ingest_repository,
    investigation_markdown,
    investigate,
    repository_overview,
    test_runs,
)


def _require_streamlit() -> None:
    if st is None:
        raise RuntimeError("Streamlit is not installed.")


def _init_state() -> None:
    for key, value in {
        "repository_result": None,
        "git_result": None,
        "pytest_result": None,
        "investigation": None,
        "ai_result": None,
        "selected_test_id": None,
        "step_done": 0,
    }.items():
        st.session_state.setdefault(key, value)


def _provider_status() -> tuple[str, str, bool]:
    provider = os.getenv("BUGTRAIL_LLM_PROVIDER", "groq")
    model = os.getenv("BUGTRAIL_LLM_MODEL", "openai/gpt-oss-120b")
    key_name = "GROQ_API_KEY" if provider.lower() == "groq" else "BUGTRAIL_LLM_API_KEY"
    return provider, model, bool(os.getenv(key_name))


def _css() -> None:
    st.markdown("""
    <style>
    .stApp { background: #f8fafc; color: #0f172a; }
    [data-testid="stSidebar"] { background: #1e293b; color: #f1f5f9; }
    [data-testid="stSidebar"] * { color: #f1f5f9 !important; }
    [data-testid="stSidebar"] input { background: #334155 !important; color: #f1f5f9 !important; }
    h1, h2, h3 { color: #0f172a; letter-spacing: -0.02em; }
    .step-box { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px;
                padding: 1.2rem 1.5rem; margin-bottom: 1rem; }
    .step-header { font-size: 1.1rem; font-weight: 700; color: #1e40af; margin-bottom: 0.3rem; }
    .step-done { border-left: 4px solid #16a34a; }
    .step-pending { border-left: 4px solid #cbd5e1; }
    .step-active { border-left: 4px solid #2563eb; }
    .badge-done { background:#dcfce7; color:#15803d; padding:2px 10px;
                  border-radius:99px; font-size:0.75rem; font-weight:600; }
    .badge-pending { background:#f1f5f9; color:#64748b; padding:2px 10px;
                     border-radius:99px; font-size:0.75rem; font-weight:600; }
    .block-container { padding-top: 1.5rem; max-width: 1400px; }
    </style>
    """, unsafe_allow_html=True)


def _step_badge(done: bool) -> str:
    return '<span class="badge-done">✓ Done</span>' if done else '<span class="badge-pending">Pending</span>'


def main() -> None:
    _require_streamlit()
    st.set_page_config(page_title="BugTrail AI", page_icon="🧭", layout="wide", initial_sidebar_state="expanded")
    _css()
    _init_state()

    # ── Sidebar: paths + LLM status ──────────────────────────────────────────
    st.sidebar.markdown("## 🧭 BugTrail AI")
    st.sidebar.caption("Don't just find the error. Find the relationships that explain it.")
    st.sidebar.markdown("---")
    st.sidebar.markdown("### Paths")
    repository = Path(st.sidebar.text_input("Repository path", value=str(_project_root / "sample_repository"))).expanduser()
    database = Path(st.sidebar.text_input("Relate database path", value=str(_project_root / "data" / "bugtrail.rl"))).expanduser()
    _default_report = str(repository / "reports" / "pytest.xml")
    report_path_raw = Path(st.sidebar.text_input("JUnit XML path", value=_default_report)).expanduser()
    report_path = report_path_raw if report_path_raw.is_absolute() else repository / report_path_raw
    run_id = st.sidebar.text_input("Run ID (optional)", value="") or None

    st.sidebar.markdown("---")
    provider, model, configured = _provider_status()
    st.sidebar.markdown("### LLM")
    st.sidebar.caption(f"Provider: `{provider}` · Model: `{model}`")
    st.sidebar.caption("🟢 API key configured" if configured else "🔴 API key not set — AI step will be skipped")

    # ── Header ────────────────────────────────────────────────────────────────
    st.title("🧭 BugTrail AI")
    st.markdown("**Evidence-driven debugging** — connects failed tests to code, imports, Git history, and related tests in a graph, then asks an LLM to rank hypotheses from that evidence.")
    st.markdown("---")

    # ── Overview metrics ──────────────────────────────────────────────────────
    try:
        counts = repository_overview(database, repository)
    except Exception:
        counts = {}
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("📄 Files", counts.get("File", 0))
    c2.metric("⚙️ Functions", counts.get("Function", 0))
    c3.metric("🏛️ Classes", counts.get("Class", 0))
    c4.metric("📦 Modules", counts.get("Module", 0))
    c5.metric("🔖 Commits", counts.get("Commit", 0))
    c6.metric("🧪 Test Runs", counts.get("TestRun", 0))
    st.markdown("---")

    # ── Step-by-step workflow ─────────────────────────────────────────────────
    st.markdown("## How to use BugTrail AI — follow the steps below")

    # STEP 1 ── Analyze repository
    s1_done = st.session_state.repository_result is not None
    st.markdown(f'<div class="step-box {"step-done" if s1_done else "step-active"}"><div class="step-header">Step 1 · Analyze & persist repository &nbsp; {_step_badge(s1_done)}</div>Parses all Python files, extracts functions, classes, imports, and calls, and writes them to the Relate graph database.</div>', unsafe_allow_html=True)
    if st.button("▶ Analyze and persist repository", type="primary", use_container_width=True, key="btn_repo"):
        with st.spinner("Analyzing repository…"):
            try:
                st.session_state.repository_result = ingest_repository(repository, database)
                st.session_state.step_done = max(st.session_state.step_done, 1)
                st.success(f"✓ Analyzed {len(st.session_state.repository_result.analysis.files)} Python files.")
            except Exception as exc:
                st.error(f"Repository ingestion failed: {exc}")
    if s1_done:
        r = st.session_state.repository_result
        st.caption(f"Files: {len(r.analysis.files)} · Definitions: {len(r.analysis.definitions)} · Imports: {len(r.analysis.imports)} · Calls: {len(r.analysis.calls)} · Parse errors: {len(r.analysis.errors)}")

    st.markdown("")

    # STEP 2 ── Ingest Git history
    s2_done = st.session_state.git_result is not None
    st.markdown(f'<div class="step-box {"step-done" if s2_done else "step-active"}"><div class="step-header">Step 2 · Ingest Git history &nbsp; {_step_badge(s2_done)}</div>Reads commits from the repository\'s Git log and links changed files to commit nodes in the graph.</div>', unsafe_allow_html=True)
    git_limit = st.number_input("Commit limit", min_value=1, max_value=1000, value=100, step=10, key="git_limit")
    if st.button("▶ Ingest Git history", use_container_width=True, key="btn_git"):
        with st.spinner("Reading Git log…"):
            try:
                st.session_state.git_result = ingest_git(repository, database, int(git_limit))
                st.session_state.step_done = max(st.session_state.step_done, 2)
                g = st.session_state.git_result
                st.success(f"✓ {g.graph.commit_count} commits · {g.graph.changed_file_count} changed-file records ingested.")
            except Exception as exc:
                st.error(f"Git ingestion failed: {exc}")

    st.markdown("")

    # STEP 3 ── Run tests / ingest report
    s3_done = st.session_state.pytest_result is not None
    st.markdown(f'<div class="step-box {"step-done" if s3_done else "step-active"}"><div class="step-header">Step 3 · Run tests & ingest results &nbsp; {_step_badge(s3_done)}</div>Either run pytest now (generates a JUnit XML report) or ingest an existing report. This populates the <b>Failed tests</b> list in Step 4.</div>', unsafe_allow_html=True)

    col_run, col_ingest = st.columns(2)
    timeout = col_run.number_input("Pytest timeout (s)", min_value=1.0, max_value=3600.0, value=300.0, key="timeout")
    if col_run.button("▶ Run pytest and ingest", type="primary", use_container_width=True, key="btn_pytest"):
        with st.spinner("Running pytest…"):
            try:
                result = execute_and_ingest_pytest(repository, database, report_path, timeout, run_id)
                st.session_state.pytest_result = result
                st.session_state.step_done = max(st.session_state.step_done, 3)
                if result.execution and result.execution.error:
                    st.warning(result.execution.error)
                if result.report:
                    r = result.report
                    st.success(f"✓ {r.total} tests · {r.failed} failed · {r.errors} errors · {r.skipped} skipped")
                else:
                    st.error("Pytest did not produce a report.")
            except Exception as exc:
                st.error(f"Pytest failed: {exc}")

    col_ingest.markdown("<br>", unsafe_allow_html=True)
    if col_ingest.button("▶ Ingest existing JUnit report", use_container_width=True, key="btn_junit"):
        with st.spinner("Ingesting report…"):
            try:
                result = ingest_report(repository, database, report_path, run_id)
                st.session_state.pytest_result = result
                st.session_state.step_done = max(st.session_state.step_done, 3)
                if result.report:
                    r = result.report
                    st.success(f"✓ {r.total} tests · {r.failed} failed · {r.errors} errors · {r.skipped} skipped")
            except Exception as exc:
                st.error(f"JUnit ingestion failed: {exc}")

    if s3_done and st.session_state.pytest_result.report:
        r = st.session_state.pytest_result.report
        st.caption(f"Report: {r.total} total · {r.failed} failed · {r.errors} errors · {r.skipped} skipped")
        if st.session_state.pytest_result.execution and st.session_state.pytest_result.execution.output:
            with st.expander("Pytest output"):
                st.code(st.session_state.pytest_result.execution.output)

    st.markdown("")
    st.markdown("---")

    # STEP 4 ── Select failed test + investigate
    st.markdown("## Step 4 · Investigate a failed test")

    try:
        failures = failed_tests(database, repository)
    except Exception as exc:
        failures = []
        st.info(f"Graph not yet populated — complete Steps 1–3 first. ({exc})")

    if not failures:
        st.info("⬆️ Complete Steps 1–3 above to populate failed tests, then return here.")
    else:
        st.success(f"✓ {len(failures)} failed test result(s) found in the graph.")
        options = {
            f"{row.get('identity') or row['test_id']}  ·  run: {row.get('run_id')}  ·  {row.get('outcome')}": row
            for row in failures
        }
        selected_label = st.selectbox("Select a failed test to investigate", list(options), key="sel_test")
        selected = options[selected_label]
        selected_test_id = selected["test_id"]
        st.session_state.selected_test_id = selected_test_id

        # failure message preview
        if selected.get("failure_message"):
            st.error(f"**Failure:** {selected['failure_message'][:300]}")

        try:
            runs = test_runs(database, repository, selected_test_id)
        except Exception:
            runs = []
        run_options = {
            f"{row['run_id']}  ·  {row['outcome']}  ·  {row['run_timestamp_iso']}": row["run_id"]
            for row in runs if row["outcome"] in {"failed", "error"}
        }
        chosen_run = st.selectbox("Historical failed run", list(run_options), index=0, key="sel_run") if run_options else None

        col_d, col_l = st.columns(2)
        depth = col_d.slider("CALLS traversal depth", min_value=1, max_value=5, value=2, key="depth")
        limit = col_l.number_input("Evidence result limit", min_value=1, max_value=1000, value=100, step=10, key="limit")

        if st.button("▶ Run graph investigation", type="primary", use_container_width=True, key="btn_investigate"):
            with st.spinner("Traversing graph…"):
                try:
                    st.session_state.investigation = investigate(
                        database, repository, selected_test_id,
                        run_options.get(chosen_run) if chosen_run else None,
                        depth, int(limit),
                    )
                    st.session_state.ai_result = None
                except Exception as exc:
                    st.error(f"Investigation failed: {exc}")

    # ── Investigation results ─────────────────────────────────────────────────
    if st.session_state.investigation:
        result = st.session_state.investigation
        st.markdown("---")
        st.markdown("## Step 5 · Evidence graph & facts")

        # Failure summary
        outcome = result.failure_summary.get("outcome", "").upper()
        msg = result.failure_summary.get("message") or "No failure message"
        st.error(f"**{outcome}:** {msg}")
        if result.failure_summary.get("traceback"):
            with st.expander("📋 Full traceback"):
                st.code(result.failure_summary["traceback"])

        # ── THE GRAPH ────────────────────────────────────────────────────────
        st.markdown("### 🔗 Evidence graph")
        st.caption("Each node is a graph entity (test, function, file, commit). Edges show how they are related.")
        graph = build_investigation_graph(result)
        node_count = len(graph.get("nodes", []))
        edge_count = len(graph.get("edges", []))
        st.caption(f"{node_count} nodes · {edge_count} edges")
        if components:
            components.html(render_graph_html(graph, height=520), height=540, scrolling=True)
        else:
            st.warning("Streamlit components unavailable — graph cannot be rendered.")

        # ── Evidence tabs ────────────────────────────────────────────────────
        st.markdown("### 📊 Evidence details")
        st.caption("The tabs below show the raw graph evidence used to build the graph above.")
        tabs = st.tabs(["🔍 Direct facts", "🔗 Code dependencies", "🧪 Related tests", "🔖 Commits", "📜 History"])
        with tabs[0]:
            if result.direct_facts:
                for item in result.direct_facts:
                    st.markdown(f"**{item.evidence_type}** · `{item.evidence_id}`")
                    st.caption(item.description)
            else:
                st.info("No direct facts found.")
        with tabs[1]:
            if result.code_dependencies:
                for item in result.code_dependencies:
                    st.markdown(f"**{item.evidence_type}** · `{item.evidence_id}`")
                    st.caption(item.description)
            else:
                st.info("No code dependencies found.")
        with tabs[2]:
            if result.related_tests:
                for item in result.related_tests:
                    st.markdown(f"**{item.evidence_type}** · `{item.evidence_id}`")
                    st.caption(item.description)
            else:
                st.info("No related tests found.")
        with tabs[3]:
            if result.relevant_commits:
                for item in result.relevant_commits:
                    st.markdown(f"**{item.evidence_type}** · `{item.evidence_id}`")
                    st.caption(item.description)
            else:
                st.info("No relevant commits found.")
        with tabs[4]:
            if result.historical_failures:
                for item in result.historical_failures:
                    st.markdown(f"**{item.evidence_type}** · `{item.evidence_id}`")
                    st.caption(item.description)
            else:
                st.info("No historical failures found.")

        if result.unknowns:
            st.warning("\n".join(result.unknowns))

        # ── AI analysis ──────────────────────────────────────────────────────
        st.markdown("---")
        st.markdown("## Step 6 · AI root-cause analysis")
        st.caption("The LLM receives only the verified graph evidence above — it cannot fabricate facts not in the graph.")
        _, configured = _provider_status()[1], _provider_status()[2]
        if not configured:
            st.warning("⚠️ No API key configured. Set `GROQ_API_KEY` in your environment to enable AI analysis.")

        if st.button("▶ Analyze with AI", type="primary", use_container_width=True, key="btn_ai", disabled=not configured):
            with st.spinner("Asking LLM to rank hypotheses from graph evidence…"):
                try:
                    st.session_state.ai_result = analyze_with_ai(
                        database, repository,
                        result.target_test["test_id"],
                        result.selected_run.get("run_id"), 2, 100, 50_000, 300,
                    )
                except Exception as exc:
                    st.error(f"AI investigation failed: {exc}")

        ai_result: AgentRunResult | None = st.session_state.ai_result
        if ai_result:
            if ai_result.report is None:
                st.warning(f"AI analysis unavailable: {ai_result.error}")
            else:
                report = ai_result.report
                st.info(f"**Summary:** {report.summary}")
                col_facts, col_hyp = st.columns(2)
                with col_facts:
                    st.markdown("#### ✅ Verified facts")
                    for fact in report.verified_facts:
                        st.success(f"{fact.fact}  ·  `{', '.join(fact.evidence_ids)}`")
                with col_hyp:
                    st.markdown("#### 🔎 Ranked hypotheses")
                    for h in report.root_cause_hypotheses:
                        with st.expander(f"{h.confidence.upper()} · {h.hypothesis}"):
                            st.write(h.reasoning)
                            st.caption(f"Supporting: {', '.join(h.supporting_evidence_ids) or 'none'}")
                            st.caption(f"Contradicting: {', '.join(h.contradicting_evidence_ids) or 'none'}")
                if report.recommended_diagnostic_steps:
                    st.markdown("#### 🛠️ Diagnostic steps")
                    for step in report.recommended_diagnostic_steps:
                        st.write(f"- {step}")

        # ── Export ───────────────────────────────────────────────────────────
        st.markdown("---")
        st.markdown("## Export")
        export_payload = ai_result.to_dict() if ai_result else {"status": "graph_only", "investigation": result.to_dict()}
        col_j, col_m = st.columns(2)
        col_j.download_button("⬇ Download JSON", json.dumps(export_payload, indent=2, sort_keys=True), "bugtrail-investigation.json", "application/json", use_container_width=True)
        col_m.download_button("⬇ Download Markdown", investigation_markdown(result, ai_result), "bugtrail-investigation.md", "text/markdown", use_container_width=True)


if __name__ == "__main__":
    main()
