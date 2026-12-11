# BugTrail AI

> "Don't just find the error. Find the relationships that explain it."

BugTrail AI is an evidence-driven debugging tool for Python repositories. A traceback tells you *where* a test failed. BugTrail AI tells you *why* — by connecting the failed test to the functions it exercises, the imports those functions depend on, the Git commits that last touched those files, and other tests that share the same code paths. All of that evidence lives in a persistent [Relate](https://relatedb.ai) graph database. An optional LLM step ranks root-cause hypotheses strictly from that verified graph evidence — it cannot fabricate facts that are not in the graph.

---

## Problem statement

When a test fails in a large Python codebase, the traceback shows the immediate error site but hides the dependency chain that led to it. Developers must manually trace imports, call graphs, and Git history to understand whether the failure is caused by a logic bug, a recently changed dependency, or a shared utility that broke multiple tests at once. BugTrail AI automates that traversal and presents the evidence as a navigable graph.

---

## Architecture

```
Streamlit dashboard  (streamlit_app.py)
    └── dashboard_service.py          orchestration layer
            ├── ingestion/parser.py   AST analysis (Python built-in ast)
            ├── ingestion/relate_graph.py   write graph nodes/edges
            ├── ingestion/git.py / git_graph.py   Git CLI extraction
            ├── ingestion/pytest_report.py / pytest_graph.py   JUnit XML
            ├── investigation.py      Cypher traversal queries
            └── agent.py              evidence-grounded LLM call
                    └── Relate  data/bugtrail.rl   (source of truth)
```

### How Relate is used

Relate (`relate-db==1.6.0`) is an embedded graph database with a Cypher query interface. BugTrail AI uses it as the single source of truth for all graph entities:

| Node label | What it represents |
|---|---|
| `Repository` | The analysed repository root |
| `File` | A Python source file |
| `Module` | An imported module name |
| `Class` | A class definition |
| `Function` | A function or method definition |
| `Reference` | An unresolved call target (attribute call) |
| `Commit` | A Git commit |
| `HistoricalFileReference` | A path from Git history with no current `File` node |
| `TestRun` | A pytest execution |
| `Test` | An individual test function |
| `TestResult` | The outcome of one test in one run |

All writes use `MERGE` so repeated ingestion runs are idempotent. The database file is `data/bugtrail.rl`. It is excluded from Git and must be created locally by following the setup instructions below.

---

## Technology stack

- Python 3.12
- [Relate](https://relatedb.ai) (`relate-db==1.6.0`) — embedded graph database
- Python built-in `ast` — static analysis, no external parser
- Git CLI — commit and file-change history
- pytest + JUnit XML — test execution and result ingestion
- Streamlit — dashboard UI
- OpenAI-compatible HTTP chat completions (Groq as default provider)

The application is **read-only** during investigation and AI analysis. It does not modify source code, generate patches, or execute diagnostic commands.

---

## Installation

### Prerequisites

- Python 3.12 (3.11 may work but is untested)
- Git installed and on `PATH`
- Windows, macOS, or Linux

### Steps

```bash
# 1. Clone the repository
git clone https://github.com/<your-username>/bugtrail-ai.git
cd bugtrail-ai

# 2. Create and activate a virtual environment
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate

# 3. Install dependencies
python -m pip install -r requirements.txt
```

The `data/` directory contains only a `.gitkeep` placeholder. The Relate database (`data/bugtrail.rl`) is created automatically the first time you run any ingestion command or click any ingestion button in the dashboard.

---

## Groq API configuration

BugTrail AI uses Groq as the default LLM provider. The AI analysis step is optional — the graph investigation works without it.

1. Get a free API key at <https://console.groq.com>
2. Copy `.env.example` to `.env`:

```bash
cp .env.example .env   # macOS / Linux
copy .env.example .env  # Windows
```

3. Open `.env` and set your key:

```
BUGTRAIL_LLM_PROVIDER=groq
BUGTRAIL_LLM_MODEL=llama-3.3-70b-versatile
GROQ_API_KEY=your-groq-api-key-here
BUGTRAIL_LLM_BASE_URL=https://api.groq.com/openai/v1
BUGTRAIL_LLM_TIMEOUT_SECONDS=60
```

`.env` is gitignored and will never be committed. The dashboard loads it automatically at startup. If no key is configured, the AI button is disabled and a warning is shown — graph evidence is always preserved.

To use a different OpenAI-compatible provider, set `BUGTRAIL_LLM_PROVIDER` to any value other than `groq` and set `BUGTRAIL_LLM_API_KEY` instead.

---

## Running the dashboard

```bash
streamlit run src/bugtrail_ai/streamlit_app.py
```

Open <http://localhost:8501> in your browser. The sidebar shows the repository path, database path, and LLM status. The main area walks you through six numbered steps.

---

## Step-by-step workflow

The dashboard guides you through each step with status badges. The same operations are available as CLI commands if you prefer.

### Step 1 — Analyze and persist the repository

**Dashboard:** click **▶ Analyze and persist repository**

**CLI:**
```bash
python -m src.bugtrail_ai.ingestion.relate_cli sample_repository
```

Parses all Python files with the built-in `ast` module and writes `Repository`, `File`, `Module`, `Class`, `Function`, `Reference`, and relationship nodes to Relate using `MERGE`. Parse errors (e.g. intentional syntax errors) are logged at DEBUG level and do not abort ingestion.

### Step 2 — Ingest Git history

**Dashboard:** click **▶ Ingest Git history**

**CLI:**
```bash
python -m src.bugtrail_ai.ingestion.git_cli sample_repository --limit 100
```

Reads up to `--limit` commits from the repository's Git log using NUL-delimited output. Creates `Commit` nodes and `CHANGED` relationships to `File` nodes. Paths with no matching `File` node become `HistoricalFileReference` nodes.

### Step 3 — Ingest test results

**Run pytest and ingest (generates a fresh report):**

Dashboard: click **▶ Run pytest and ingest**

```bash
python -m src.bugtrail_ai.ingestion.pytest_cli \
  --repository sample_repository \
  --run \
  --report sample_repository/reports/pytest.xml \
  --timeout 300 \
  --run-id demo-run-001
```

**Ingest an existing JUnit XML report:**

Dashboard: click **▶ Ingest existing JUnit report**

```bash
python -m src.bugtrail_ai.ingestion.pytest_cli \
  --repository sample_repository \
  --report sample_repository/reports/pytest.xml \
  --run-id demo-run-001
```

Pytest is **never run automatically** — only when `--run` is supplied or the explicit button is clicked. Results are stored as `TestRun`, `Test`, and `TestResult` nodes. `EXERCISES` relationships are created where a test function can be statically matched to a source definition.

### Step 4 — Select a failed test

After ingestion, the **Investigation** section shows a dropdown of all failed tests found in the graph. Select one to proceed.

### Step 5 — Run graph investigation

**Dashboard:** click **▶ Run graph investigation**

**CLI:**
```bash
python -m src.bugtrail_ai.investigation_cli \
  --repository sample_repository \
  --test-id "test_payment.py::test_payment_validation" \
  --database data/bugtrail.rl
```

Traverses the graph from the failed test outward: exercised definitions → call graph (configurable depth) → file definitions → imports → commits that changed those files → other tests sharing the same definitions. Returns a bounded evidence set with stable `evidence:*` IDs.

The evidence graph is rendered as an SVG in the dashboard showing nodes (test, function, file, commit) and labelled edges (EXERCISES, CALLS, DEFINES, IMPORTS, CHANGED).

### Step 6 — AI root-cause analysis (optional)

**Dashboard:** click **▶ Analyze with AI**

**CLI:**
```bash
python -m src.bugtrail_ai.agent_cli \
  --repository sample_repository \
  --test-id "test_payment.py::test_payment_validation" \
  --database data/bugtrail.rl \
  --json
```

The agent passes only the bounded graph evidence to the LLM. Every hypothesis the model returns must cite a valid `evidence:*` ID — uncited or invalid citations are rejected. Verified graph facts and model hypotheses are displayed separately so judges and users can distinguish what the graph proved from what the model inferred.

---

## Example output

Running the investigation on `test_payment_validation` (the deliberately failing test in `sample_repository`) produces evidence like:

```
FAILED: AssertionError: Expected short card to pass — this should fail

Evidence graph: 14 nodes · 13 edges

Direct facts
  test        test_payment.py::test_payment_validation
  failed_result  run demo-run-001 · outcome: failed

Code dependencies
  EXERCISES   test_payment_validation → test_payment_validation (Function)
  CALLS       test_payment_validation → Payment (Class, models.py)
  CALLS       test_payment_validation → validate_payment (Function, payments.py)
  CALLS       test_payment_validation → normalize_card (Function, utils.py)  [depth 2]
  CALLS       test_payment_validation → payment.is_valid (unresolved reference)  [depth 2]

Commits
  3095d41  "Add payment validation tests"  changed test_payment.py
```

---

## Running the tests

```bash
python -m pytest tests/ -v
```

Expected result: **21 passed**. Tests cover graph ingestion, Git ingestion, pytest ingestion, investigation queries, the agent, and the dashboard service. No network calls are made during tests.

---

## Known limitations

- **Unresolved calls:** attribute calls such as `payment.is_valid()` are stored as `Reference` nodes. They appear in the evidence graph but cannot be traversed further because the static analyser does not resolve receiver types.
- **EXERCISES mapping:** a `Test → Function` relationship is only created when the test function name can be matched to a definition in the same repository. Tests that call helpers indirectly may not be linked.
- **Single-writer constraint:** Relate opens the `.rl` store with an exclusive write lock. Do not run two ingestion processes against the same database file simultaneously.
- **No live browser validation:** the dashboard was import-validated and all service functions were tested, but a live Streamlit browser session with a live Groq request was not part of the automated test suite.
- **Read-only investigation:** the tool never modifies source files, generates patches, or executes suggested diagnostic commands.

---

## Project structure

```
bugtrail-ai/
├── .env.example                  copy to .env and add your Groq key
├── .streamlit/config.toml        light theme
├── data/
│   └── .gitkeep                  database created here at runtime
├── sample_repository/            demo Python project with one failing test
│   ├── app.py
│   ├── models.py
│   ├── payments.py
│   ├── utils.py
│   ├── broken.py                 intentional syntax error (tests graceful handling)
│   ├── pytest.ini
│   └── sample_tests/
│       ├── conftest.py
│       └── test_payment.py       3 passing + 1 deliberately failing test
├── src/bugtrail_ai/
│   ├── ingestion/
│   │   ├── parser.py             AST analysis
│   │   ├── relate_graph.py       graph write operations
│   │   ├── relate_cli.py         CLI: repository ingestion
│   │   ├── git.py / git_graph.py Git extraction + graph writes
│   │   ├── git_cli.py            CLI: Git ingestion
│   │   ├── pytest_report.py / pytest_graph.py   JUnit XML + graph writes
│   │   └── pytest_cli.py         CLI: pytest ingestion
│   ├── investigation.py          Cypher traversal queries
│   ├── investigation_cli.py      CLI: investigation
│   ├── agent.py                  evidence-grounded LLM call
│   ├── agent_cli.py              CLI: AI investigation
│   ├── dashboard_service.py      orchestration for the dashboard
│   ├── dashboard_graph.py        SVG graph renderer
│   └── streamlit_app.py          Streamlit UI
├── tests/                        21 unit tests
└── requirements.txt
```
