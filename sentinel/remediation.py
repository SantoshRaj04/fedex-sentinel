"""Read-only remediation recommendation builder.

Produces a structured ApprovalPackage strictly from Diagnosis + ReadOnlyStore
evidence. Never executes, applies, or mutates anything on the platform.
"""
import hashlib
import statistics
from typing import Optional

from .config import CONFIDENCE_APPROVAL_THRESHOLD, OBSERVATION_MINUTES
from .models import ApprovalPackage, Diagnosis, IncidentBrief, ValidationPlan
from .security import redact


def _safe_list(items: list[str]) -> list[str]:
    return [redact(str(x)) for x in items]


def _verified_evidence_ids(store, brief: IncidentBrief, diagnosis: Diagnosis) -> list[str]:
    raw: list[str] = []
    for claim in diagnosis.causal_chain:
        raw.extend(claim.evidence_ids)
    raw.extend(diagnosis.failure_domain_evidence_ids)
    raw.extend(brief.metric_evidence)
    out = []
    for eid in raw:
        if eid in store.ledger and eid not in out:
            out.append(eid)
    return out


def _find_cited_record(store, diagnosis: Diagnosis, prefix: str) -> tuple[Optional[str], Optional[dict]]:
    for claim in diagnosis.causal_chain:
        for eid in claim.evidence_ids:
            if eid.startswith(prefix) and eid in store.ledger:
                return eid, store.ledger[eid]
    return None, None


def _build_validation_plan(store, brief: IncidentBrief) -> ValidationPlan:
    origin = brief.origin_service
    t0 = brief.first_anomaly_ts or 0
    metrics = list(store.metric_names(origin)) if origin else []
    baselines: dict[str, float] = {}
    criteria: list[str] = []
    end_ts = max(0, t0 - 1)
    for m in metrics:
        pts = store.get_metrics(origin, m, 0, end_ts)
        vals = [float(p["value"]) for p in pts]
        if vals:
            med = round(statistics.median(vals), 3)
            baselines[m] = med
            criteria.append(
                f"{m} on '{origin}' stays within 10% of pre-onset baseline median ({med}) "
                f"for {OBSERVATION_MINUTES} consecutive minutes."
            )
    if not criteria:
        criteria.append(
            f"Error and latency metrics remain stable for {OBSERVATION_MINUTES} consecutive minutes."
        )
    return ValidationPlan(
        metrics_to_watch=metrics,
        baseline_values=baselines,
        success_criteria=_safe_list(criteria),
        observation_minutes=OBSERVATION_MINUTES,
    )


def _package_id(store, brief: IncidentBrief, diagnosis: Diagnosis, evidence_ids: list[str]) -> str:
    primary_detail = ""
    if evidence_ids and evidence_ids[0] in store.ledger:
        rec = store.ledger[evidence_ids[0]]
        primary_detail = str(rec.get("key") or rec.get("sha") or rec.get("message") or "")
    seed = "|".join([
        str(brief.origin_service or ""),
        str(brief.first_anomaly_ts or 0),
        diagnosis.root_cause_type,
        evidence_ids[0] if evidence_ids else "none",
        primary_detail,
        diagnosis.summary,
    ])
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]
    return f"pkg-{digest}"


def recommend(store, brief: IncidentBrief, diagnosis: Diagnosis) -> ApprovalPackage:
    """Build a redacted ApprovalPackage that stops at awaiting_human_approval or investigation_only."""
    evidence_ids = _verified_evidence_ids(store, brief, diagnosis)
    validation_plan = _build_validation_plan(store, brief)
    target = diagnosis.service or brief.origin_service
    unknowns = _safe_list(list(diagnosis.missing_evidence))
    pkg_id = _package_id(store, brief, diagnosis, evidence_ids)

    rc = diagnosis.root_cause_type
    det_rc = diagnosis.deterministic_root_cause_type or rc
    det_conf = (
        diagnosis.deterministic_confidence
        if diagnosis.deterministic_confidence is not None
        else diagnosis.confidence
    )
    eff_conf = min(diagnosis.confidence, det_conf)
    low_conf = eff_conf < CONFIDENCE_APPROVAL_THRESHOLD
    llm_commentary = redact(diagnosis.llm_commentary) if diagnosis.llm_commentary else None

    if det_rc == "unknown" or rc == "unknown" or low_conf:
        if low_conf and rc != "unknown" and det_rc != "unknown":
            unknowns.append(
                f"Diagnosis confidence ({eff_conf}%) is below the approval threshold "
                f"({CONFIDENCE_APPROVAL_THRESHOLD}%)."
            )
        next_steps = [
            f"Inspect additional logs and metrics around '{target}' before and after t={brief.first_anomaly_ts}.",
            "Collect distributed traces covering inbound and outbound calls for affected services.",
            "Review recent operational events and deployments outside the default lookback window.",
        ]
        if unknowns:
            next_steps.append("Gather the missing evidence items listed below and re-run diagnosis.")
        return ApprovalPackage(
            package_id=pkg_id,
            incident_summary=redact(diagnosis.summary),
            failure_domain=diagnosis.failure_domain,
            root_cause_type=det_rc if det_rc == "unknown" else rc,
            action_type="investigate_only",
            title=redact(f"Investigation only for '{target}' (no change proposed)"),
            target_service=target,
            proposed_steps=_safe_list(next_steps),
            evidence_ids=evidence_ids,
            risks=_safe_list([
                "Applying an unverified remediation with insufficient confidence may cause unrelated regressions or mask the true cause."
            ]),
            expected_impact=redact(
                "No platform change is proposed; completing these checks improves confidence before any remediation is considered."
            ),
            validation_plan=validation_plan,
            rollback_plan=_safe_list(["No change proposed; no rollback required."]),
            confidence=eff_conf,
            status="investigation_only",
            what_we_do_not_know=unknowns,
            llm_commentary=llm_commentary,
        )

    if rc == "code_change":
        commit_eid, commit_rec = _find_cited_record(store, diagnosis, "commit:")
        sha = str(commit_rec.get("sha")) if commit_rec and commit_rec.get("sha") else (
            commit_eid.split(":", 1)[1] if commit_eid else "unknown"
        )
        svc = (commit_rec.get("service") if commit_rec else None) or target
        return ApprovalPackage(
            package_id=pkg_id,
            incident_summary=redact(diagnosis.summary),
            failure_domain=diagnosis.failure_domain,
            root_cause_type=rc,
            action_type="revert_commit",
            title=redact(f"Revert commit {sha} on '{svc}'"),
            target_service=svc,
            proposed_steps=_safe_list([
                f"Review commit {sha} diff and dependent callers on '{svc}' (evidence: {commit_eid or 'n/a'}).",
                f"Prepare a revert or targeted fix for commit {sha} via standard peer-reviewed change control.",
                f"Validate the revert in a non-production environment before deploying to '{svc}' after human approval.",
                f"Monitor validation metrics for {OBSERVATION_MINUTES} minutes post-rollout.",
            ]),
            evidence_ids=evidence_ids,
            risks=_safe_list([
                f"Reverting commit {sha} may also remove unrelated changes bundled in the same commit.",
                "Downstream consumers expecting the newer behavior may require coordinated compatibility checks.",
            ]),
            expected_impact=redact(
                f"Restores prior code behavior on '{svc}' before commit {sha}, stopping fault propagation downstream."
            ),
            validation_plan=validation_plan,
            rollback_plan=_safe_list([
                f"Re-apply commit {sha} on '{svc}' if the revert causes regressions or fails to restore baseline metrics."
            ]),
            confidence=eff_conf,
            status="awaiting_human_approval",
            what_we_do_not_know=unknowns,
            llm_commentary=llm_commentary,
        )

    if rc == "config_change":
        cfg_eid, cfg_rec = _find_cited_record(store, diagnosis, "config:")
        cfg_key = redact(str(cfg_rec.get("key", "unknown"))) if cfg_rec else "unknown"
        old_val = redact(str(cfg_rec.get("old", "unknown"))) if cfg_rec else "unknown"
        new_val = redact(str(cfg_rec.get("new", "unknown"))) if cfg_rec else "unknown"
        svc = (cfg_rec.get("service") if cfg_rec else None) or target
        return ApprovalPackage(
            package_id=pkg_id,
            incident_summary=redact(diagnosis.summary),
            failure_domain=diagnosis.failure_domain,
            root_cause_type=rc,
            action_type="restore_config",
            title=redact(f"Restore '{cfg_key}' on '{svc}' to '{old_val}'"),
            target_service=svc,
            proposed_steps=_safe_list([
                f"Confirm the active value of '{cfg_key}' on '{svc}' is currently '{new_val}' (evidence: {cfg_eid or 'n/a'}).",
                f"Prepare a configuration change restoring '{cfg_key}' from '{new_val}' back to previous value '{old_val}'.",
                f"Apply gradually after human approval and verify '{svc}' reloads cleanly.",
                f"Monitor validation metrics for {OBSERVATION_MINUTES} minutes post-change.",
            ]),
            evidence_ids=evidence_ids,
            risks=_safe_list([
                f"Restoring '{cfg_key}' to '{old_val}' may undo intentional tuning or raise resource consumption.",
                "Cached configuration values may persist briefly until all instances refresh.",
            ]),
            expected_impact=redact(
                f"Reverts '{cfg_key}' on '{svc}' to its pre-incident setting ('{old_val}'), resolving the correlated failure."
            ),
            validation_plan=validation_plan,
            rollback_plan=_safe_list([
                f"Set '{cfg_key}' on '{svc}' back to '{new_val}' if restoring '{old_val}' introduces unexpected regressions."
            ]),
            confidence=eff_conf,
            status="awaiting_human_approval",
            what_we_do_not_know=unknowns,
            llm_commentary=llm_commentary,
        )

    if rc == "resource_exhaustion":
        return ApprovalPackage(
            package_id=pkg_id,
            incident_summary=redact(diagnosis.summary),
            failure_domain=diagnosis.failure_domain,
            root_cause_type=rc,
            action_type="scale_or_raise_limit",
            title=redact(f"Raise resource limits or scale capacity on '{target}'"),
            target_service=target,
            proposed_steps=_safe_list([
                f"Confirm saturation on '{target}' using container/host memory, CPU, and storage telemetry.",
                f"Propose raising the constrained resource limit or horizontally scaling '{target}' capacity.",
                f"Submit capacity adjustment for human approval and roll out progressively.",
                f"Monitor resource utilization and validation metrics for {OBSERVATION_MINUTES} minutes.",
            ]),
            evidence_ids=evidence_ids,
            risks=_safe_list([
                "Increasing limits or replica count raises infrastructure cost and can mask an underlying leak or runaway job.",
                "Rolling restarts while applying new limits may briefly interrupt in-flight requests.",
            ]),
            expected_impact=redact(
                f"Adds headroom on '{target}' to stabilize restarts and latency while deeper capacity/leak analysis completes."
            ),
            validation_plan=validation_plan,
            rollback_plan=_safe_list([
                f"Revert resource limits and replica count on '{target}' to previous baseline settings if telemetry shows excess unused headroom or instability."
            ]),
            confidence=eff_conf,
            status="awaiting_human_approval",
            what_we_do_not_know=unknowns,
            llm_commentary=llm_commentary,
        )

    # rc == "upstream_dependency"
    return ApprovalPackage(
        package_id=pkg_id,
        incident_summary=redact(diagnosis.summary),
        failure_domain=diagnosis.failure_domain,
        root_cause_type=rc,
        action_type="resilience_and_escalate",
        title=redact(f"Add retry/backoff/fallback and escalate dependency issue at '{target}'"),
        target_service=target,
        proposed_steps=_safe_list([
            f"Prepare bounded retry with exponential backoff, jitter, and graceful fallback on outbound calls from '{target}'.",
            f"Escalate to the external dependency owner with redacted error evidence and anomaly onset t={brief.first_anomaly_ts}.",
            "Track vendor/gateway status telemetry until recovery is confirmed.",
            f"Monitor validation metrics for {OBSERVATION_MINUTES} minutes after mitigations are enabled.",
        ]),
        evidence_ids=evidence_ids,
        risks=_safe_list([
            "Unbounded or aggressive retries can amplify load on a degraded upstream dependency.",
            "Fallback paths may temporarily return stale or degraded results.",
        ]),
        expected_impact=redact(
            f"Contains cascading failures at '{target}' and downstream services while the external dependency owner restores service."
        ),
        validation_plan=validation_plan,
        rollback_plan=_safe_list([
            f"Disable temporary fallback/backoff overrides on '{target}' and resume standard outbound policy once dependency health stabilizes."
        ]),
        confidence=diagnosis.confidence,
        status="awaiting_human_approval",
        what_we_do_not_know=unknowns,
    )
