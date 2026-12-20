# Sentinel — Read-Only Incident Diagnosis Agent

A read-only LangGraph incident diagnosis agent for chained data platforms (`ingestion -> queue -> transform -> warehouse -> api`). It detects sustained anomalies, correlates upstream code/config changes and error signatures, optionally uses Gemini (`google-genai`) with strict prompt-injection guardrails, verifies every cited evidence ID against a tool-output ledger, and renders results in a Streamlit dashboard.

## Architecture

```mermaid
flowchart TD
    DB[("SQLite World (simulator.py)")]
    Config["config/run_config.json\n(model, temperature, seed, prompt_hash)"]

    subgraph RO["Read-Only Boundary (sentinel/store.py)"]
        Store["ReadOnlyStore\n(mode=ro + PRAGMA query_only=ON)"]
        Redact["PII & Secret Redaction\n(security.redact)"]
        Ledger[("Evidence Ledger\n(evidence_id -> redacted record)")]
        Trace[("Read-Only Tool Trace")]
        Store --> Redact
        Redact --> Ledger
        Store --> Trace
    end

    DB -. "read-only SQL" .-> Store

    subgraph Graph["LangGraph StateGraph (sentinel/graph.py)"]
        Start(["START"])
        Sanitize["sanitize\n(security.redact + wrap_untrusted)"]
        Observe["observe\n(detector.detect: robust z-score)"]
        NoiseEnd(["END (noise)"])
        Investigate["investigate\n(investigator.investigate)"]
        Verify["verify\n(verifier.verify)"]
        Report["report\n(final report + status)"]
        EndNode(["END (reported)"])

        Start --> Sanitize --> Observe
        Observe -- "is_incident = False\n(noise)" --> NoiseEnd
        Observe -- "is_incident = True" --> Investigate
        Investigate --> Verify --> Report --> EndNode
    end

    subgraph Guard["LLM Guardrails & Fallback (sentinel/llm.py)"]
        Wrap["Prompt-Injection Wrapping\n(security.redact + wrap_untrusted +\nUNTRUSTED_SYSTEM_DIRECTIVE)"]
        Gemini["Gemini API (google-genai)\ntemperature=0, seed=42\nvalid_evidence_ids only"]
        Fallback["Deterministic Fallback\n(no key or API error)"]
        Wrap --> Gemini
        Gemini -. "on error / missing key" .-> Fallback
        Gemini --> Config
        Fallback --> Config
    end

    Store --> Observe
    Store --> Investigate
    Investigate --> Wrap
    Gemini --> Investigate
    Fallback --> Investigate
    Ledger --> Verify
    Ledger -. "expandable redacted records" .-> UI["Streamlit Dashboard\n(dashboard/app.py)"]
    Report --> UI
    Trace --> UI
```

## Quick Start

### Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt langgraph google-genai python-dotenv streamlit
```

*(Optional)* To enable the Gemini LLM for hypothesis ranking and plain-English summaries, create a `.env` file (gitignored):

```env
GEMINI_API_KEY=your_key_here
# Optional override (defaults to gemini-4-hydrogen)
# GEMINI_MODEL=gemini-4-hydrogen
```

If `GEMINI_API_KEY` is unset or the API fails, Sentinel automatically falls back to deterministic diagnosis logic and logs the run metadata (`model`, `temperature`, `seed`, `prompt_hash`, `mode`) to `config/run_config.json`.

### One-Command Demo

Launch the interactive Streamlit dashboard:

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

Or run all four scenarios from the CLI:

```powershell
.\.venv\Scripts\python.exe -m sentinel.cli --all
```

### Run Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

*(All 22 tests pass using deterministic fallback and mocked LLM clients — no live API key required.)*

## Results per Scenario

Collected via `sentinel.pipeline.run_graph()` (deterministic mode, seed `7`):

| Scenario | Is Incident | Severity | Origin Service | Root Cause Type | Attributed Service | Confidence | Missing Evidence | Tool Calls | Ledger Records | Graph Status |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `bad_commit` | `True` | `high` | `transform` | `code_change` | `transform` | `95%` | `0` | `17` | `1231` | `reported` |
| `bad_config` | `True` | `medium` | `warehouse` | `config_change` | `warehouse` | `92%` | `0` | `19` | `1231` | `reported` |
| `upstream_timeout` | `True` | `high` | `ingestion` | `upstream_dependency` | `ingestion` | `62%` | `2` | `13` | `1230` | `reported` |
| `noise` | `False` | `none` | `None` | `-` | `-` | `-` | `0` | `10` | `1200` | `noise` |

## Key Safety Guarantees

- **Read-only enforcement**: `sentinel/store.py` opens SQLite with `mode=ro` and `PRAGMA query_only=ON`. No write, execute, or delete tools exist.
- **Input & output redaction**: `security.redact()` strips API keys, bearer tokens, emails, and IP addresses before data leaves the store and again before any LLM prompt.
- **Prompt-injection isolation**: All external log, commit, and config text is escaped and wrapped in `<untrusted_data>` tags via `security.wrap_untrusted()`, paired with `security.UNTRUSTED_SYSTEM_DIRECTIVE`.
- **Anti-hallucination verification**: `sentinel/llm.py` filters returned `evidence_id` values against `store.ledger`, and `sentinel/verifier.py` downgrades any unbacked claim (`-25` confidence) with an explicit verifier note.
- **No scenario hardcoding**: Detection, investigation, graph routing, and dashboard rendering never branch on scenario names, error strings, or filenames.

## Repository Layout

- `sentinel/store.py` — Read-only SQLite evidence boundary, redaction, ledger, and tool trace.
- `sentinel/security.py` — Secret/PII regex redaction and `<untrusted_data>` prompt wrapping.
- `sentinel/detector.py` — Robust median/MAD z-score anomaly observer with sustained-run rule.
- `sentinel/investigator.py` — Topology traversal, temporal correlation, optional LLM hooks, and fallback synthesis.
- `sentinel/llm.py` — Optional `google-genai` Interactions API wrapper (`temperature=0`, fixed seed, `config/run_config.json` logging).
- `sentinel/verifier.py` — Ledger check that downgrades unbacked or fabricated evidence IDs.
- `sentinel/graph.py` — LangGraph `StateGraph` with typed Pydantic state (`SentinelState`).
- `sentinel/pipeline.py` — `run()` (direct pipeline) and `run_graph()` (LangGraph runner).
- `dashboard/app.py` — Streamlit UI with scenario simulation, confidence gauge, expandable redacted evidence, missing-evidence callout, and read-only tool trace.
- `tests/` — Unit, security, graph parity, and mocked-LLM verification tests.
