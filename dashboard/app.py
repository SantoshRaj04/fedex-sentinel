"""Streamlit dashboard for the read-only Sentinel incident diagnosis agent."""
import json
import os
import sys
import tempfile
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sentinel import audit, llm
from sentinel.export import render_markdown, to_redacted_dict
from sentinel.graph import SentinelState, build_graph
from sentinel.simulator import SCENARIOS, build
from sentinel.store import ReadOnlyStore


def _run_investigation(scenario: str) -> dict:
    db_path = os.path.join(tempfile.gettempdir(), f"sentinel_dashboard_{scenario}.db")
    build(scenario, db_path)
    llm.start_run_usage()
    store = ReadOnlyStore(db_path)
    try:
        app = build_graph(store)
        result = app.invoke(SentinelState(db_path=db_path))
        ledger = dict(store.ledger)
        usage = llm.finalize_run_usage(tool_calls=len(store.trace))
    finally:
        store._c.close()

    if isinstance(result, SentinelState):
        return {
            "scenario": scenario,
            "brief": result.brief,
            "diagnosis": result.diagnosis,
            "package": result.package,
            "trace": result.trace,
            "ledger_size": result.ledger_size,
            "status": result.status,
            "ledger": ledger,
            "usage": usage,
        }
    return {
        "scenario": scenario,
        "brief": result.get("brief"),
        "diagnosis": result.get("diagnosis"),
        "package": result.get("package"),
        "trace": result.get("trace", []),
        "ledger_size": result.get("ledger_size", 0),
        "status": result.get("status"),
        "ledger": ledger,
        "usage": usage,
    }


def _confidence_color(confidence: int) -> str:
    if confidence >= 70:
        return "#16a34a"
    if confidence >= 40:
        return "#d97706"
    return "#dc2626"


def _severity_color(severity: str) -> str:
    return {
        "high": "#dc2626",
        "medium": "#d97706",
        "low": "#2563eb",
        "none": "#16a34a",
    }.get(severity, "#64748b")


def _render_confidence_gauge(confidence: int) -> None:
    clamped = max(0, min(100, int(confidence)))
    color = _confidence_color(clamped)
    radius = 52
    circumference = 3.14159265 * radius
    filled = circumference * (clamped / 100.0)
    dash_array = f"{filled:.1f} {circumference:.1f}"
    html = f"""
    <div style="display:flex;flex-direction:column;align-items:center;justify-content:center;padding:8px 0;">
      <svg width="160" height="100" viewBox="0 0 160 100" role="img" aria-label="Confidence {clamped}%">
        <path d="M 28 82 A {radius} {radius} 0 0 1 132 82"
              fill="none" stroke="#e2e8f0" stroke-width="14" stroke-linecap="round" />
        <path d="M 28 82 A {radius} {radius} 0 0 1 132 82"
              fill="none" stroke="{color}" stroke-width="14" stroke-linecap="round"
              stroke-dasharray="{dash_array}" />
        <text x="80" y="72" text-anchor="middle" font-size="26" font-weight="700" fill="{color}">
          {clamped}%
        </text>
        <text x="80" y="92" text-anchor="middle" font-size="11" fill="#64748b">
          CONFIDENCE
        </text>
      </svg>
    </div>
    """
    st.markdown(html, unsafe_allow_html=True)


def _render_evidence_expander(eid: str, ledger: dict) -> None:
    with st.expander(f"Evidence ID: {eid}"):
        record = ledger.get(eid)
        if record is None:
            st.error(f"Evidence ID `{eid}` was not found in the read-only ledger.")
        else:
            st.caption("Raw (redacted) record from ReadOnlyStore ledger")
            st.json(record)


def _render_root_cause_card(diag, ledger: dict) -> None:
    st.subheader("Root Cause")
    with st.container(border=True):
        left, right = st.columns([2.2, 1])
        with left:
            rc_label = diag.root_cause_type.replace("_", " ").title()
            st.markdown(f"### {rc_label}")
            st.markdown(
                f"**Service:** `{diag.service or 'unknown'}` &nbsp;&nbsp;|&nbsp;&nbsp; "
                f"**Failure domain:** `{diag.failure_domain}`"
            )
            st.write(diag.summary)
            if diag.confidence_breakdown:
                bcols = st.columns(len(diag.confidence_breakdown))
                for col, (k, v) in zip(bcols, diag.confidence_breakdown.items()):
                    col.metric(k.replace("_", " ").title(), v)
        with right:
            _render_confidence_gauge(diag.confidence)

        if diag.verifier_notes:
            st.caption("Verifier notes: " + " | ".join(diag.verifier_notes))

        if diag.timeline:
            st.markdown("#### Timeline")
            for idx, ev in enumerate(diag.timeline, start=1):
                suffix = f" (`{ev.evidence_id}`)" if ev.evidence_id else ""
                st.markdown(f"{idx}. **`t={ev.ts}`** — {ev.event}{suffix}")
                if ev.evidence_id and ev.evidence_id in ledger:
                    with st.expander(f"Timeline evidence: {ev.evidence_id}"):
                        st.json(ledger[ev.evidence_id])

    if diag.alternatives:
        with st.expander("Competing hypotheses / alternatives"):
            st.dataframe(diag.alternatives, width="stretch")


def _render_approval_package_panel(pkg, scenario: str, ledger: dict) -> None:
    st.subheader("Approval package")
    st.warning("Agent stopped at the human approval gate. No changes have been applied.")

    pkg_data = to_redacted_dict(pkg)
    pkg_json = json.dumps(pkg_data, indent=2)
    pkg_md = render_markdown(pkg_data)
    is_investigation_only = pkg.status == "investigation_only"

    with st.container(border=True):
        top_left, top_right = st.columns([2.2, 1])
        with top_left:
            st.markdown(f"### {pkg.title}")
            st.markdown(
                f"**Package ID:** `{pkg.package_id}` &nbsp;&nbsp;|&nbsp;&nbsp; "
                f"**Action:** `{pkg.action_type}` &nbsp;&nbsp;|&nbsp;&nbsp; "
                f"**Status:** `{pkg.status}`"
            )
            st.markdown(
                f"**Target service:** `{pkg.target_service or 'unknown'}` &nbsp;&nbsp;|&nbsp;&nbsp; "
                f"**Failure domain:** `{pkg.failure_domain}` &nbsp;&nbsp;|&nbsp;&nbsp; "
                f"**Confidence:** `{pkg.confidence}%`"
            )
        with top_right:
            st.download_button(
                "Download JSON",
                data=pkg_json,
                file_name=f"{scenario}_{pkg.package_id}.json",
                mime="application/json",
                width="stretch",
            )
            st.download_button(
                "Download Markdown",
                data=pkg_md,
                file_name=f"{scenario}_{pkg.package_id}.md",
                mime="text/markdown",
                width="stretch",
            )

        if is_investigation_only:
            st.info(
                "This package is **investigation_only**. No fix is proposed and **Approve** is disabled "
                "until additional evidence raises diagnosis confidence above the approval threshold."
            )
            st.markdown("#### Investigation plan")
        else:
            st.markdown("#### Proposed steps")
        for idx, step in enumerate(pkg.proposed_steps, start=1):
            st.markdown(f"{idx}. {step}")

        c_risk, c_impact = st.columns(2)
        with c_risk:
            st.markdown("#### Risks")
            for risk in pkg.risks:
                st.markdown(f"- {risk}")
        with c_impact:
            st.markdown("#### Expected impact")
            st.write(pkg.expected_impact)

        vp = pkg.validation_plan
        c_val, c_roll = st.columns(2)
        with c_val:
            st.markdown("#### Validation plan")
            st.markdown(f"**Observation window:** {vp.observation_minutes} minutes")
            if vp.metrics_to_watch:
                st.markdown(
                    "**Metrics to watch:** " + ", ".join(f"`{m}`" for m in vp.metrics_to_watch)
                )
            if vp.baseline_values:
                st.markdown("**Baseline values (pre-onset median):**")
                for metric, val in vp.baseline_values.items():
                    st.markdown(f"- `{metric}`: `{val}`")
            st.markdown("**Success criteria:**")
            for crit in vp.success_criteria:
                st.markdown(f"- {crit}")
        with c_roll:
            st.markdown("#### Rollback plan")
            for step in pkg.rollback_plan:
                st.markdown(f"- {step}")

        if pkg.what_we_do_not_know:
            st.markdown("#### What we do not know")
            for item in pkg.what_we_do_not_know:
                st.markdown(f"- {item}")

        if pkg.llm_commentary:
            st.markdown("#### LLM commentary")
            st.info(pkg.llm_commentary)

        st.markdown("#### Cited evidence")
        if pkg.evidence_ids:
            for eid in pkg.evidence_ids:
                _render_evidence_expander(eid, ledger)
        else:
            st.caption("No evidence IDs attached to this package.")

        st.divider()
        st.markdown("#### Human decision (records to `audit/decisions.jsonl` only)")
        reviewer = st.text_input("Reviewer name", key=f"reviewer_{pkg.package_id}")
        note = st.text_area("Decision note", key=f"note_{pkg.package_id}", height=80)

        b1, b2, b3 = st.columns(3)
        approve_clicked = b1.button(
            "Approve",
            type="primary",
            disabled=is_investigation_only,
            key=f"approve_{pkg.package_id}",
            width="stretch",
        )
        reject_clicked = b2.button(
            "Reject",
            key=f"reject_{pkg.package_id}",
            width="stretch",
        )
        send_back_clicked = b3.button(
            "Send back",
            key=f"send_back_{pkg.package_id}",
            width="stretch",
        )

        decision = None
        if approve_clicked and not is_investigation_only:
            decision = "approve"
        elif reject_clicked:
            decision = "reject"
        elif send_back_clicked:
            decision = "send_back"

        if decision is not None:
            saved = audit.record_decision(
                package_id=pkg.package_id,
                decision=decision,
                reviewer=reviewer.strip() or "unspecified-reviewer",
                note=note.strip(),
            )
            st.session_state["last_audit_record"] = saved

        saved_record = st.session_state.get("last_audit_record")
        if saved_record and saved_record.get("package_id") == pkg.package_id:
            st.success(f"Audit record saved (`decision={saved_record['decision']}`). No platform changes were applied.")
            st.json(saved_record)


def _render_causal_chain(diag, ledger: dict) -> None:
    st.subheader("Causal Chain")
    for idx, claim in enumerate(diag.causal_chain, start=1):
        with st.container(border=True):
            st.markdown(f"**{idx}.** {claim.text}")
            if not claim.evidence_ids:
                st.warning("No verified evidence IDs attached to this claim.")
                continue
            for eid in claim.evidence_ids:
                _render_evidence_expander(eid, ledger)


def _render_missing_evidence(diag) -> None:
    st.subheader("Missing Evidence")
    if diag.missing_evidence:
        items = "\n".join(f"- {item}" for item in diag.missing_evidence)
        st.warning(items)
    else:
        st.info("No missing evidence gaps were flagged for this diagnosis.")


def _render_trace(trace: list[dict], ledger_size: int) -> None:
    st.subheader("Read-Only Tool Call Trace")
    c1, c2 = st.columns(2)
    c1.metric("Read-only tool calls", len(trace))
    c2.metric("Ledger records collected", ledger_size)
    if not trace:
        st.caption("No tool calls recorded.")
        return
    for idx, step in enumerate(trace, start=1):
        tool = step.get("tool", "unknown")
        args = step.get("args", {})
        summary = ", ".join(f"{k}={v}" for k, v in args.items() if v is not None)
        with st.expander(f"Step {idx}: `{tool}({summary})`"):
            st.json({"step": idx, "tool": tool, "args": args})


def main() -> None:
    st.set_page_config(page_title="Sentinel Incident Diagnosis", page_icon="🔎", layout="wide")
    st.title("Sentinel Incident Diagnosis")
    st.caption("Read-only LangGraph diagnosis agent (`mode=ro`, `PRAGMA query_only=ON`, redacted ledger).")

    with st.sidebar:
        st.header("Simulation")
        scenario = st.selectbox("Scenario", options=list(SCENARIOS.keys()))
        run_clicked = st.button("Inject failure & investigate", type="primary", width="stretch")
        st.divider()
        st.caption("Read-only boundary enforced at the SQLite driver layer. No write, execute, or delete tools exist.")

    if run_clicked:
        with st.spinner(f"Running read-only investigation for `{scenario}`..."):
            st.session_state["last_run"] = _run_investigation(scenario)
            st.session_state.pop("last_audit_record", None)

    result = st.session_state.get("last_run")
    if not result:
        st.info("Select a scenario in the sidebar and click **Inject failure & investigate**.")
        return

    brief = result["brief"]
    diag = result["diagnosis"]
    pkg = result["package"]
    trace = result["trace"]
    ledger = result["ledger"]
    ledger_size = result["ledger_size"]

    sev_color = _severity_color(brief.severity)
    if not brief.is_incident:
        st.success("**No incident** — sustained baseline deviation was not detected.")
    else:
        st.error(
            f"**Incident detected** — origin service `{brief.origin_service}` "
            f"(first anomaly at `t={brief.first_anomaly_ts}`)."
        )

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Status", "No incident" if not brief.is_incident else "Incident")
    m2.markdown(
        f"<div style='font-size:0.875rem;color:#64748b;margin-bottom:2px;'>Severity</div>"
        f"<div style='font-size:1.5rem;font-weight:700;color:{sev_color};'>{brief.severity.upper()}</div>",
        unsafe_allow_html=True,
    )
    m3.metric("Origin Service", brief.origin_service or "None")
    m4.metric("Affected Services", ", ".join(brief.affected_services) if brief.affected_services else "None")
    st.caption(f"Detector reason: {brief.reason}")

    st.divider()

    if brief.is_incident and diag is not None:
        _render_root_cause_card(diag, ledger)
        if pkg is not None:
            _render_approval_package_panel(pkg, result["scenario"], ledger)
        col_chain, col_missing = st.columns([1.8, 1])
        with col_chain:
            _render_causal_chain(diag, ledger)
        with col_missing:
            _render_missing_evidence(diag)
    else:
        st.subheader("Diagnosis")
        st.info(
            "No incident was raised. The LangGraph exited at `observe -> noise -> END` "
            "without running investigation or generating an approval package."
        )

    st.divider()
    _render_trace(trace, ledger_size)


if __name__ == "__main__":
    main()
