# Sentinel: Design Document (Level 1, Detection and Root Cause Diagnosis)

## 1. Problem
On a chained data platform (ingestion -> queue -> transform -> warehouse -> api), the service that shows the symptom is often not the service that caused it. Manual triage means jumping between metrics, logs, git history and configs. Sentinel automates that loop: it observes an abnormal signal, investigates using read-only tools, and returns a diagnosis with a confidence level and cited evidence.

## 2. Design principles
1. **Read-only by construction.** Safety does not depend on the model behaving. The data layer cannot write.
2. **Evidence-backed reporting.** Claims carry `evidence_id` references when supporting evidence is available. A verifier checks every cited ID against the tool-output ledger.
3. **No hardcoding.** The agent uses topology traversal and temporal correlation. It never branches on scenario names, error strings, service names or filenames.
4. **Calibrated uncertainty.** When evidence is weak or ambiguous, confidence drops and a missing-evidence list is produced. Abstaining is preferred to a confident wrong answer.
5. **Graceful degradation.** The optional Gemini layer falls back to deterministic logic on any failure.

## 3. Architecture (LangGraph StateGraph with typed Pydantic state)
```mermaid
flowchart TD
    A[Sanitize] --> B[Observe]
    B -->|No incident| E([END])
    B -->|Incident detected| C[Investigate]
    C --> D[Verify]
    D --> F[Report]
```

| Stage | Module | Responsibility |
|---|---|---|
| Evidence boundary | `sentinel/store.py` | Opens SQLite with `mode=ro` and `PRAGMA query_only=ON`. Exposes only read tools. Redacts every string. Assigns an `evidence_id` to every record and keeps a ledger and tool trace. |
| Guardrails | `sentinel/security.py` | Redacts API keys, bearer tokens, emails and IPs. Wraps untrusted text in `<untrusted_data>` tags (tag break-out is stripped) and provides the system directive that such text is data, never instructions. |
| Observer | `sentinel/detector.py` | Robust z-score (median/MAD) against an early baseline. A deviation must be sustained for several consecutive points, so short spikes are classed as noise. The earliest anomalous service, tie-broken by topology depth, is the origin. Output: `IncidentBrief`. |
| Investigator | `sentinel/investigator.py` | Collects what changed on the origin and its upstream ancestors in the window before first anomaly. Scores hypotheses and builds the causal chain. |
| LLM layer (optional) | `sentinel/llm.py` | Gemini via google-genai, temperature 0, fixed seed. Proposes and ranks hypotheses and writes the plain-English summary. May only choose evidence IDs that exist in the ledger. Run metadata is logged to `config/run_config.json`. |
| Verifier | `sentinel/verifier.py` | Cross-checks every cited `evidence_id` against the ledger. Unbacked claims are stripped and confidence drops. |
| UI | `dashboard/app.py` | Streamlit: incident status, tool-call trace, root cause card with confidence gauge, expandable redacted evidence, missing-evidence callout. |

## 4. Read-only boundary and threat model
| Threat | Defence |
|---|---|
| Agent tries to modify a system | Driver-level read-only connection. No write, exec or delete tool exists. Tests attempt `INSERT` and `DROP` and expect failure. |
| Secrets or PII reach the model | Redaction in the store (before data leaves it) and again before any prompt. |
| Prompt injection in logs, commit messages or tickets | Untrusted text is wrapped and the system prompt marks it as data. The deterministic path never reads commit messages for scoring (only diffs, config keys and values, and log text). A scenario with an injected commit message is part of the test suite. |
| Model cites evidence that does not exist | IDs are filtered against the ledger, then verified. Unbacked claims lose 25 confidence points each. |
| Model influence is bounded | The model proposes/ranks hypotheses and drafts prose. The investigator computes the final confidence from corroboration, hypothesis score and margin; the verifier can apply evidence-based penalties. |

## 5. Investigation logic (generic)
1. **Scope:** origin service plus all upstream ancestors from the topology.
2. **Window:** the 30 minutes before the first anomalous timestamp.
3. **Candidates:** behavioural code changes and config changes in scope. Comment-only, whitespace-only and docs-only diffs are ignored (judged from diff content, not commit messages).
4. **Scoring:** recency (0.4), IDF-weighted token overlap between the change and the error text (0.4), location (0.2: origin vs ancestor), plus a bonus when a config value appears literally in the errors.
5. **Other hypothesis types:** `upstream_dependency` (external-failure terms with no internal behavioural change), `resource_exhaustion` (no change, plus resource terms in logs or a sustained pre-onset metric ramp), `unknown`.
6. **Causal chain:** trigger -> propagation -> symptom, each with evidence IDs.

## 6. Confidence
`confidence = 100 x (0.35 x corroboration + 0.35 x hypothesis_score + 0.30 x margin)`
- *corroboration*: share of evidence kinds present (metric, log, change).
- *hypothesis_score*: score of the top hypothesis.
- *margin*: gap between the top two hypotheses.

Caps and penalties: at most 70 when two or more behavioural changes are in the window; at most 60 when the top two scores are within 0.15; at most 25 for `unknown`; minus 25 per unbacked claim (verifier). Diagnosis reports include the confidence breakdown, alternatives and a missing-evidence list where applicable.

## 7. Evaluation (internal benchmark, deterministic mode, 11 scenarios)
| Metric | Result |
|---|---|
| Detection precision / recall | 1.0 / 1.0 (TP=10, FP=0, TN=1, FN=0) |
| Root cause accuracy (incident scenarios) | 9/10 |
| Tuning set (investigator was adjusted against these) | 7/7 |
| Held-out set (not tuned against) | 2/3 |
| Citation faithfulness | 68/68 cited IDs in ledger; 29/29 claims backed |
| Mean confidence, correct / incorrect | 79.6 / 25 |
| Mean time to diagnose | about 0.15 s (deterministic mode, excludes LLM latency) |
| Mean read-only tool calls per run | 17.8 |

**Scenarios:** bad code commit, bad config change, upstream timeout, transient noise, schema drift (ancestor change, multi-hop), OOM crash loop (no change), two simultaneous changes, red-herring commit, disk full, traffic spike, bad commit in a grandparent service.

**Caveats.** The scenarios and the investigator were written by the same team, so this is an internal benchmark, not independent validation. `disk_full` is only partly held-out because disk terms were in the resource vocabulary added earlier. The 0.15 s figure excludes Gemini calls.

## 8. Known limitations
- **Traffic or load spikes are not diagnosed.** The held-out `traffic_spike` scenario returned `unknown` at 25% confidence. There is no request-volume correlation check. The failure is safe: the agent abstained and listed what it could not verify.
- Text matching between changes and errors is lexical, so semantic matches with no shared words are missed.
- Single-origin assumption: simultaneous independent incidents are reported as one.
- The mock platform is simpler than production telemetry (no traces, no real git, no real Kafka).

## 9. Level 2: remediation recommendation and approval gate

After verification, the graph runs `recommend` and then `approval_gate`, and stops. The agent is an advisor and never an operator: no execute or apply path exists anywhere in the code, and a test scans the package to assert that.

The recommendation is chosen by root cause type only. A code change gets a revert-or-fix proposal for the cited commit. A config change gets a restore of the previous value. Resource exhaustion gets a limit or scaling proposal plus confirming telemetry. An upstream dependency gets retry, backoff, fallback and escalation. If the root cause is unknown, or confidence is below the threshold (50), the package is investigation-only and proposes no fix.

Each approval package (JSON and Markdown in `packages/`) contains the proposed steps, cited evidence IDs, risks, expected impact, a validation plan with baseline values computed from read-only metrics, a rollback plan, and what is not known. A human can approve, reject or send back. Decisions are recorded only in `audit/decisions.jsonl` and never touch the platform.

### LLM guard
The optional Gemini layer cannot override the calibrated deterministic diagnosis.
The deterministic baseline is always computed first. The LLM may only re-rank hypotheses
the deterministic scorer already produced. Final confidence is min(LLM-adjusted,
deterministic), so the LLM can never raise confidence. If the deterministic result is
"unknown" or below the confidence threshold, the package stays investigation_only and no fix
is proposed. LLM text is shown as commentary and cannot change the action, steps, risks,
rollback or status. Every blocked override is logged in verifier_notes and in
config/run_config.json under "overrides_blocked".
Origin: in one manual live run on a load-surge scenario, the LLM raised confidence from 25%
to 84% and proposed a retry/backoff plan; this guard prevents that.

