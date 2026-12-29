# Sentinel: Read-Only Incident Diagnosis Agent

IITM FedEx SMART Center Hackathon, Level 1: Detection and Root Cause Diagnosis.

Sentinel is a read-only LangGraph agent for chained data platforms (ingestion -> queue -> transform -> warehouse -> api). It detects sustained anomalies, investigates upstream code and config changes and error signatures using read-only tools, and returns a diagnosis with a confidence score, a causal chain, cited evidence and a list of what could not be verified. It can optionally use Gemini, with strict prompt-injection guardrails. Every cited evidence ID is verified against a tool-output ledger.

## Architecture

```mermaid
flowchart TD
    A[Abnormal signal] --> S[sanitize]
    subgraph RO[Read-only boundary: sentinel/store.py]
        DB[(SQLite mode=ro + query_only)]
        T[Read-only tools: get_metrics, query_logs, get_recent_commits, get_config]
        L[Evidence ledger + tool trace]
        DB --> T --> L
    end
    S --> O[observe: median/MAD z-score, sustained-run rule]
    O -->|no sustained anomaly| N[END: noise]
    O -->|incident| I[investigate: topology + temporal correlation]
    I <--> T
    I -.optional.-> W[security.redact + wrap_untrusted + system directive]
    W -.-> G[Gemini via google-genai, temp 0, fixed seed]
    I --> V[verify: every evidence_id must exist in ledger]
    V --> R[report: root cause, confidence, causal chain, missing evidence]
    R --> UI[Streamlit dashboard]
    L --> V
```

## Quick start

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Optional: enable the Gemini layer by creating a gitignored `.env` file:

```
GEMINI_API_KEY=your_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
```

If the key is missing or the API call fails, Sentinel falls back to deterministic diagnosis logic. Each run records model, temperature, seed, prompt hash and mode in `config/run_config.json`.

### Demo

```powershell
# Interactive dashboard
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py

# All scenarios from the CLI
.\.venv\Scripts\python.exe -m sentinel.cli --all

# Evaluation table (writes eval_results.json)
.\.venv\Scripts\python.exe scripts/evaluate.py
```

### Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Tests cover read-only enforcement, secret redaction, prompt-injection handling, the verifier, graph parity, all scenarios, and a mocked LLM (no live API key needed).

## Results

Deterministic mode, seed 7, 11 scenarios on a simulated platform.

| Scenario | Ground truth | Predicted | Correct | Confidence | Set |
|---|---|---|---|---|---|
| bad_commit | code_change @ transform | code_change @ transform | Yes | 95 | tuning |
| bad_config | config_change @ warehouse | config_change @ warehouse | Yes | 94 | tuning |
| upstream_timeout | upstream_dependency @ ingestion | upstream_dependency @ ingestion | Yes | 62 | tuning |
| noise | no incident | no incident | Yes | n/a | tuning |
| schema_drift | config_change @ ingestion | config_change @ ingestion | Yes | 94 | tuning |
| oom_crash_loop | resource_exhaustion @ transform | resource_exhaustion @ transform | Yes | 71 | tuning |
| two_changes | config_change @ warehouse | config_change @ warehouse | Yes | 98 | tuning |
| red_herring | config_change @ warehouse | config_change @ warehouse | Yes | 55 | tuning |
| disk_full | resource_exhaustion @ warehouse | resource_exhaustion @ warehouse | Yes | 58 | held-out (partial) |
| traffic_spike | resource_exhaustion @ ingestion | unknown @ ingestion | **No** | 25 | held-out |
| bad_commit_in_ancestor | code_change @ queue | code_change @ queue | Yes | 89 | held-out |

| Metric | Result |
|---|---|
| Detection precision / recall | 1.0 / 1.0 (TP=10, FP=0, TN=1, FN=0) |
| Root cause accuracy (incident scenarios) | 9/10 (tuning 7/7, held-out 2/3) |
| Citation faithfulness | 68/68 cited IDs in ledger, 29/29 claims backed |
| Mean confidence, correct / incorrect | 79.6 / 25 |
| Mean time to diagnose | about 0.15 s (deterministic mode, excludes LLM latency) |
| Mean read-only tool calls per run | 17.8 |

Full per-scenario traces (brief, diagnosis, tool calls) are in `traces/`.

## Limitations

- **Benchmark results are from deterministic mode** (with Gemini disabled). Optional LLM output is strictly bounded by a safety guard in `sentinel/investigator.py` and `sentinel/remediation.py`: the LLM can only re-rank deterministic candidates, cannot raise confidence above the deterministic score, cannot override an `unknown` or below-threshold abstention (`investigation_only`), and stores its text only as **LLM commentary** without changing `action_type`, `proposed_steps`, `risks`, `rollback_plan`, or `status`. Every blocked override is logged in `verifier_notes` and `config/run_config.json` under `overrides_blocked`.
- This is an **internal benchmark**: the team wrote both the scenarios and the investigator. It is not independent validation.
- **Traffic or load spikes are not diagnosed.** `traffic_spike` returned `unknown` at 25% confidence, because there is no request-volume correlation check yet. The agent abstained and listed missing evidence instead of guessing.
- `disk_full` is only partly held-out, since disk terms were already in the resource vocabulary.
- Matching between changes and errors is lexical. Semantic matches with no shared words are missed.
- The mock platform is simpler than production telemetry (no real traces, git or Kafka).

## Safety guarantees

- **Read-only enforcement:** `sentinel/store.py` opens SQLite with `mode=ro` and `PRAGMA query_only=ON`. No write, execute or delete tool exists. Tests attempt writes and expect failure.
- **Redaction:** `security.redact()` masks API keys, bearer tokens, emails and IPs before data leaves the store and again before any LLM prompt.
- **Prompt-injection isolation:** external log, commit and config text is wrapped in `<untrusted_data>` tags (`security.wrap_untrusted()`) with a system directive that it is data, never instructions. One scenario contains an injected commit message, and the agent ignores it.
- **Anti-hallucination:** `sentinel/llm.py` filters returned evidence IDs against the ledger, and `sentinel/verifier.py` strips unbacked claims and lowers confidence by 25 per claim.
- **No scenario hardcoding:** detection, investigation, routing and the dashboard never branch on scenario names, error strings, service names or filenames.

## Level 2: Remediation Recommendations & Human Approval Gate

After diagnosis and ledger verification, Sentinel generates a redacted `ApprovalPackage` and stops strictly at `approval_gate -> END`:

```text
START -> sanitize -> observe
      -> [noise -> END | investigate -> verify -> recommend -> approval_gate -> END]
```

- **No execution path:** `sentinel/store.py` and `sentinel/security.py` remain unchanged. There is no execute or apply node anywhere in the codebase.
- **Failure domain & timeline:** `Diagnosis` includes a classified `failure_domain` (with cited `evidence_id`s) and a time-ordered `timeline` covering relevant changes, first anomaly, first error, and downstream propagation.
- **Remediation packages (`sentinel/remediation.py`):** chooses actions solely by `root_cause_type` (`revert_commit`, `restore_config`, `scale_or_raise_limit`, `resilience_and_escalate`), computing `validation_plan.baseline_values` from pre-onset medians via read-only `get_metrics`. When `root_cause_type == "unknown"` or `confidence < CONFIDENCE_APPROVAL_THRESHOLD` (`50`, in `sentinel/config.py`), it emits `status="investigation_only"` with no fix and disables **Approve** in the dashboard.
- **Human decision audit (`sentinel/audit.py`):** dashboard **Approve**, **Reject**, and **Send back** buttons append redacted JSONL records to `audit/decisions.jsonl` only — approving never triggers any platform action.
- **Exports & usage totals:** `sentinel/export.py` writes matching redacted `packages/<scenario>.json` and `packages/<scenario>.md` files, `traces/<scenario>.json` includes the approval package, and `config/run_config.json` logs `model`, `temperature`, `seed`, `prompt_hash`, and per-run `usage` (`llm_calls`, `input_tokens`, `output_tokens`, `tool_calls`).

```powershell
# Print Level 2 reports for multi-hop code change, low-confidence abstention, and noise
.\.venv\Scripts\python.exe scripts/demo_level2.py

# Export JSON + Markdown approval packages to packages/
.\.venv\Scripts\python.exe scripts/export_packages.py

# Export full redacted traces (including approval packages) to traces/
.\.venv\Scripts\python.exe scripts/export_traces.py
```

## Documentation

- [Design document](docs/DESIGN.md)
- [Approval packages](docs/APPROVAL.md)
- [Usage declaration](USAGE_DECLARATION.md)
- [Reasoning traces](traces/)
- [Exported approval packages](packages/)

## Third-party software

| Library | Version | Licence |
| :--- | :--- | :--- |
| `langgraph` | `1.3.5` | MIT |
| `google-genai` | `3.12.0` | Apache-2.0 |
| `streamlit` | `1.68.0` | Apache-2.0 |
| `pydantic` | `2.14.4` | MIT |
| `pytest` | `9.2.0` | MIT |
| `python-dotenv` | `1.2.4` | BSD-3-Clause |

## Repository layout

- `sentinel/store.py`: read-only evidence boundary, redaction, ledger, tool trace
- `sentinel/security.py`: redaction and `<untrusted_data>` wrapping
- `sentinel/detector.py`: median/MAD anomaly observer with sustained-run rule
- `sentinel/investigator.py`: topology traversal, temporal correlation, hypothesis scoring, optional LLM hooks
- `sentinel/llm.py`: optional Gemini wrapper (temperature 0, fixed seed, run logging)
- `sentinel/verifier.py`: ledger check for cited evidence
- `sentinel/graph.py`: LangGraph StateGraph with typed Pydantic state
- `sentinel/pipeline.py`: `run()` (direct) and `run_graph()` (LangGraph)
- `sentinel/simulator.py`: mock platform with injectable failure scenarios
- `dashboard/app.py`: Streamlit UI
- `scripts/evaluate.py`: evaluation harness; `scripts/export_traces.py`: trace export
- `tests/`: unit, security, scenario, graph-parity and mocked-LLM tests
