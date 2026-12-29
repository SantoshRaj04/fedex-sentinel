# Approval Packages (Level 2)

In Level 2, Sentinel extends the read-only Level 1 diagnosis pipeline with a structured remediation recommendation and a **human approval gate**.

```text
START -> sanitize -> observe
      -> [noise -> END | investigate -> verify -> recommend -> approval_gate -> END]
```

Nothing is ever executed, applied, or written to the platform database. `sentinel/store.py` and `sentinel/security.py` are unchanged, there is no execute/apply node after `approval_gate`, and noise cases produce no approval package.

## Real Package Format (`sentinel.models.ApprovalPackage`)

Every incident package is serialized identically as `packages/<scenario>.json` and `packages/<scenario>.md` (with `security.redact()` applied to every text field and export):

| Field | Type | Description |
| :--- | :--- | :--- |
| `package_id` | `str` | Deterministic SHA-256-derived identifier (`pkg-...`). |
| `incident_summary` | `str` | Redacted summary from diagnosis. |
| `failure_domain` | `FailureDomain` | Classified domain (`data_pipeline`, `schema_change`, `sql_transform`, `cloud_service`, `auth_permissions`, `connectivity`, `infra_config`, `api_rate_limit_dependency`, `data_quality`, `code_defect`, `other`). |
| `root_cause_type` | `RootCauseType` | `code_change`, `config_change`, `upstream_dependency`, `resource_exhaustion`, or `unknown`. |
| `action_type` | `str` | `revert_commit`, `restore_config`, `scale_or_raise_limit`, `resilience_and_escalate`, or `investigate_only`. |
| `title` | `str` | Short human-readable action or investigation title. |
| `target_service` | `str \| null` | Service where the proposed action or follow-up applies. |
| `proposed_steps` | `list[str]` | Ordered remediation steps (or investigation steps when `investigation_only`). |
| `evidence_ids` | `list[str]` | Cited ledger IDs; every ID is verified to exist in `store.ledger`. |
| `risks` | `list[str]` | Concrete risks and potential side effects. |
| `expected_impact` | `str` | Expected effect of the proposal. |
| `validation_plan` | `ValidationPlan` | `metrics_to_watch`, `baseline_values` (pre-onset medians via read-only `get_metrics`), `success_criteria`, `observation_minutes`. |
| `rollback_plan` | `list[str]` | Concrete rollback steps (or note that no change is proposed). |
| `confidence` | `int` (`0–100`) | Verifier-adjusted diagnosis confidence. |
| `status` | `Literal` | `awaiting_human_approval` or `investigation_only` (when `root_cause_type == "unknown"` or `confidence < CONFIDENCE_APPROVAL_THRESHOLD`, default `50`). |
| `what_we_do_not_know` | `list[str]` | Missing evidence items and low-confidence notes. |
| `allowed_decisions` | `list[Literal]` | `["approve", "reject", "send_back"]`. |

## Human Decision Audit Log (`audit/decisions.jsonl`)

`sentinel/audit.py` exposes `record_decision(package_id, decision, reviewer, note)` which validates `decision` in `("approve", "reject", "send_back")`, redacts text with `security.redact()`, and appends one JSON line to `audit/decisions.jsonl`. It never imports `sqlite3`, `store`, `pipeline`, `graph`, or any platform tool — approving only records the decision.

```json
{"timestamp": "2026-12-29T11:15:00+00:00", "package_id": "pkg-5e7017e8414d", "decision": "approve", "reviewer": "oncall-lead", "note": "Verified diff and staging test."}
```

## Full Example (`packages/bad_commit.json`)

```json
{
  "package_id": "pkg-5e7017e8414d",
  "incident_summary": "Code Change on 'transform' broke 'transform' and propagated downstream.",
  "failure_domain": "schema_change",
  "root_cause_type": "code_change",
  "action_type": "revert_commit",
  "title": "Revert commit 9c0ffee on 'transform'",
  "target_service": "transform",
  "proposed_steps": [
    "Review commit 9c0ffee diff and dependent callers on 'transform' (evidence: commit:9c0ffee).",
    "Prepare a revert or targeted fix for commit 9c0ffee via standard peer-reviewed change control.",
    "Validate the revert in a non-production environment before deploying to 'transform' after human approval.",
    "Monitor validation metrics for 15 minutes post-rollout."
  ],
  "evidence_ids": [
    "commit:9c0ffee",
    "log:93",
    "log:97",
    "log:99",
    "metric:905",
    "metric:929",
    "metric:917"
  ],
  "risks": [
    "Reverting commit 9c0ffee may also remove unrelated changes bundled in the same commit.",
    "Downstream consumers expecting the newer behavior may require coordinated compatibility checks."
  ],
  "expected_impact": "Restores prior code behavior on 'transform' before commit 9c0ffee, stopping fault propagation downstream.",
  "validation_plan": {
    "metrics_to_watch": [
      "error_rate",
      "latency_ms"
    ],
    "baseline_values": {
      "error_rate": 0.526,
      "latency_ms": 150.255
    },
    "success_criteria": [
      "error_rate on 'transform' stays within 10% of pre-onset baseline median (0.526) for 15 consecutive minutes.",
      "latency_ms on 'transform' stays within 10% of pre-onset baseline median (150.255) for 15 consecutive minutes."
    ],
    "observation_minutes": 15
  },
  "rollback_plan": [
    "Re-apply commit 9c0ffee on 'transform' if the revert causes regressions or fails to restore baseline metrics."
  ],
  "confidence": 95,
  "status": "awaiting_human_approval",
  "what_we_do_not_know": [],
  "allowed_decisions": [
    "approve",
    "reject",
    "send_back"
  ]
}
```
