"""Investigator + synthesizer: generic topology traversal + temporal correlation.
Looks at what CHANGED upstream-of/at the origin just before first anomaly, and checks whether
the error text lines up with the change. Falls back to resource-exhaustion and
external-dependency signals, then unknown."""
import math
import re
import statistics
from collections import Counter
from .config import CONFIDENCE_APPROVAL_THRESHOLD
from .models import Claim, Diagnosis, TimelineEvent
from .security import redact
from . import llm

STOP = {"error", "batch", "record", "records", "while", "with", "from", "the", "and", "for", "key", "def", "ignore"}
EXTERNAL = {"timeout", "timed", "unreachable", "refused", "dns", "gateway", "upstream", "unavailable"}
RESOURCE = {"oom", "memory", "killed", "restart", "restarting", "evicted", "throttled", "disk", "cpu"}
_CODE_SYNTAX = re.compile(
    r"[=(){}\[\];<>]|->|=>|::|\b(?:def|class|return|import|from|if|else|elif|for|while|try|except|raise|"
    r"const|let|var|function|SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|DROP)\b"
)


def tokens(text: str) -> set:
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return {w.lower() for w in re.findall(r"[A-Za-z]+", text) if len(w) >= 3 and w.lower() not in STOP}


def ancestors(svc, edges):
    out, stack = [], [svc]
    while stack:
        cur = stack.pop()
        for u, d in edges:
            if d == cur and u not in out:
                out.append(u); stack.append(u)
    return out


def _is_behavioural_diff(diff: str) -> bool:
    """Detect whether a diff contains behavioural code changes purely from diff content."""
    if not diff or not diff.strip():
        return False
    lines = diff.splitlines()
    file_headers = [ln[4:].strip().lower() for ln in lines if ln.startswith(("+++ ", "--- "))]
    if file_headers and all(h.endswith((".md", ".rst", ".txt")) or "/docs/" in h for h in file_headers):
        return False
    plus_ws = re.sub(r"\s+", "", "".join(ln[1:] for ln in lines if ln.startswith("+") and not ln.startswith("+++")))
    minus_ws = re.sub(r"\s+", "", "".join(ln[1:] for ln in lines if ln.startswith("-") and not ln.startswith("---")))
    if plus_ws and minus_ws and plus_ws == minus_ws:
        return False
    changed = [ln[1:] for ln in lines if ln and ln[0] in "+-" and not ln.startswith(("+++", "---"))]
    body = changed if changed else lines
    for raw in body:
        s = raw.strip()
        if not s:
            continue
        if s.startswith(("#", "//", "--", "/*", "*/", "*", "<!--", ">")):
            continue
        if _CODE_SYNTAX.search(s):
            return True
    return False


def _literal_value_bonus(cfg: dict, err_texts: list[str]) -> float:
    """Return a bonus when a config change's old/new value appears literally in error logs."""
    if not err_texts:
        return 0.0
    leaf = str(cfg.get("key", "")).split(".")[-1].lower()
    values = [str(cfg.get(k, "")).strip() for k in ("old", "new")]
    values = [v for v in values if v]
    combined = "\n".join(err_texts).lower()
    for val in values:
        val_l = val.lower()
        if leaf and re.search(rf"\b{re.escape(leaf)}\s*[=:]\s*{re.escape(val_l)}\b", combined):
            return 0.15
    for val in values:
        val_l = val.lower()
        if re.fullmatch(r"\d+(?:\.\d+)?", val_l) and len(val_l) >= 2:
            if re.search(rf"(?<!\w){re.escape(val_l)}(?!\w)", combined):
                return 0.10
        elif len(val_l) >= 4 and re.search(rf"(?<!\w){re.escape(val_l)}(?!\w)", combined):
            return 0.10
    return 0.0


def _window_ramping(window: list[dict], med: float, scale: float, min_corr: float) -> bool:
    if len(window) < 5:
        return False
    xs = [float(p["ts"]) for p in window]
    ys = [float(p["value"]) for p in window]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    denom_x = sum((x - mx) ** 2 for x in xs)
    denom_y = sum((y - my) ** 2 for y in ys)
    if denom_x <= 0 or denom_y <= 0:
        return False
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = cov / denom_x
    corr = cov / math.sqrt(denom_x * denom_y)
    total_rise = slope * (xs[-1] - xs[0])
    return slope > 0 and corr >= min_corr and total_rise > 3.0 * scale and ys[-1] > med + 3.0 * scale


def _detect_pre_onset_trend(store, service: str, t0: int, lookback: int) -> list[str]:
    """Return representative pre-onset metric evidence_ids if a metric ramps upward before t0."""
    start = max(0, t0 - lookback)
    if t0 - start < 6:
        return []
    for metric in store.metric_names(service):
        pts = store.get_metrics(service, metric, 0, t0 - 1)
        base = [p["value"] for p in pts if p["ts"] < start]
        pre = [p for p in pts if start <= p["ts"] < t0]
        if len(base) < 10 or len(pre) < 6:
            continue
        med = statistics.median(base)
        mad = statistics.median(abs(x - med) for x in base) * 1.4826
        scale = max(mad, 0.05 * abs(med), 1e-3)
        if _window_ramping(pre, med, scale, min_corr=0.7):
            return list(dict.fromkeys([pre[0]["evidence_id"], pre[len(pre) // 2]["evidence_id"], pre[-1]["evidence_id"]]))
        tail = pre[-6:]
        if _window_ramping(tail, med, scale, min_corr=0.8):
            return list(dict.fromkeys([tail[0]["evidence_id"], tail[len(tail) // 2]["evidence_id"], tail[-1]["evidence_id"]]))
    return []


def _classify_failure_domain(
    root_cause_type: str,
    log_tok: set,
    top_record: dict | None,
    err_ids: list[str],
    top_eid: str | None,
) -> tuple[str, list[str]]:
    """Classify failure domain from generic keyword families and change type."""
    change_tok = set()
    if top_record:
        for field in ("key", "old", "new", "diff", "message"):
            if field in top_record and top_record[field] is not None:
                change_tok |= tokens(str(top_record[field]))
    all_tok = log_tok | change_tok
    ev_ids = list(dict.fromkeys(([top_eid] if top_eid else []) + list(err_ids)))

    families = [
        ("auth_permissions", {"auth", "unauthorized", "forbidden", "permission", "credential", "token", "cert", "certificate", "ssl", "tls", "iam", "role", "access"}),
        ("schema_change", {"schema", "validation", "field", "column", "missing", "deserialize", "deserialization", "envelope", "format", "payload", "contract"}),
        ("api_rate_limit_dependency", {"rate", "limit", "quota", "throttle", "throttled", "gateway", "vendor", "partner", "external", "timeout", "timed", "unavailable", "surge"}),
        ("connectivity", {"connection", "connect", "socket", "refused", "dns", "network", "unreachable", "reset", "host", "port"}),
        ("sql_transform", {"sql", "query", "deadlock", "lock", "isolation", "transaction", "table", "index", "join", "constraint"}),
        ("data_quality", {"null", "duplicate", "corrupt", "invalid", "overflow", "malformed", "parse", "encoding"}),
        ("cloud_service", {"pod", "container", "node", "cluster", "oom", "killed", "evicted", "disk", "partition", "space", "memory", "cpu", "storage", "restart", "restarting"}),
        ("infra_config", {"config", "setting", "parameter", "pool", "buffer", "flush", "bytes", "threshold"}),
        ("data_pipeline", {"pipeline", "lag", "stream", "ingest", "worker", "stage", "throughput", "backlog"}),
    ]

    if root_cause_type == "upstream_dependency":
        for dom in ("api_rate_limit_dependency", "connectivity"):
            for name, kws in families:
                if name == dom and (all_tok & kws):
                    return name, ev_ids
        return "api_rate_limit_dependency", ev_ids

    if root_cause_type == "resource_exhaustion":
        for dom in ("cloud_service", "infra_config", "api_rate_limit_dependency"):
            for name, kws in families:
                if name == dom and (all_tok & kws):
                    return name, ev_ids
        return "cloud_service", ev_ids

    for name, kws in families:
        if all_tok & kws:
            return name, ev_ids

    if root_cause_type == "config_change":
        return "infra_config", ev_ids
    if root_cause_type == "code_change":
        return "code_defect", ev_ids
    return "other", ev_ids


def _build_timeline(store, brief, top: dict, errs: list[dict], commits: list[dict], configs: list[dict]) -> list[TimelineEvent]:
    """Build a time-ordered timeline of relevant changes, onset, errors, and propagation."""
    events: list[TimelineEvent] = []
    top_eid = top.get("evidence_id")

    for c in commits:
        eid = c.get("evidence_id")
        if eid and eid in store.ledger and (eid == top_eid or _is_behavioural_diff(c.get("diff", ""))):
            events.append(TimelineEvent(
                ts=int(c["ts"]),
                event=redact(f"Code change on '{c['service']}' ({c.get('sha', eid)})."),
                evidence_id=eid,
            ))
    for c in configs:
        eid = c.get("evidence_id")
        if eid and eid in store.ledger:
            events.append(TimelineEvent(
                ts=int(c["ts"]),
                event=redact(
                    f"Config change on '{c['service']}': {c.get('key', '')} "
                    f"({c.get('old', '')} -> {c.get('new', '')})."
                ),
                evidence_id=eid,
            ))

    if brief.first_anomaly_ts is not None:
        first_m_eid = brief.metric_evidence[0] if brief.metric_evidence and brief.metric_evidence[0] in store.ledger else None
        events.append(TimelineEvent(
            ts=int(brief.first_anomaly_ts),
            event=redact(f"First anomaly detected on '{brief.origin_service}'."),
            evidence_id=first_m_eid,
        ))

    if errs:
        first_err = errs[0]
        err_eid = first_err["evidence_id"] if first_err.get("evidence_id") in store.ledger else None
        events.append(TimelineEvent(
            ts=int(first_err["ts"]),
            event=redact(f"First error logged on '{brief.origin_service}'."),
            evidence_id=err_eid,
        ))

    for svc, eid in zip(brief.affected_services[1:], brief.metric_evidence[1:]):
        rec = store.ledger.get(eid)
        if rec is not None and "ts" in rec:
            events.append(TimelineEvent(
                ts=int(rec["ts"]),
                event=redact(f"Anomaly propagated to '{svc}' ({rec.get('metric', 'metric')})."),
                evidence_id=eid,
            ))

    events.sort(key=lambda e: e.ts)
    return events


def investigate(store, brief, lookback=30, llm_client=None) -> Diagnosis:
    o, t0 = brief.origin_service, brief.first_anomaly_ts
    topo = store.topology()
    scope = [o] + ancestors(o, topo["edges"])
    errs = store.query_logs(o, t0 - 2, store.horizon(), level="ERROR")
    err_texts = [e["message"] for e in errs]
    log_tok = set().union(*[tokens(m) for m in err_texts]) if err_texts else set()
    pattern = Counter(re.sub(r"\d+", "N", m) for m in err_texts).most_common(1)
    err_ids = [e["evidence_id"] for e in errs[:3]]

    commits, configs = [], []
    candidates = []
    for svc in scope:
        for c in store.get_recent_commits(svc, t0 - lookback, t0):
            commits.append(c)
            if _is_behavioural_diff(c["diff"]):
                cand_tok = tokens(c["diff"])
                candidates.append(("code_change", svc, c, cand_tok, 0.0))
        for c in store.get_config(svc, t0 - lookback, t0):
            configs.append(c)
            cand_tok = tokens(c["key"] + " " + str(c["old"]) + " " + str(c["new"]))
            bonus = _literal_value_bonus(c, err_texts)
            candidates.append(("config_change", svc, c, cand_tok, bonus))

    n_docs = max(len(candidates), 1)
    df = Counter()
    for _, _, _, cand_tok, _ in candidates:
        for tok in cand_tok:
            df[tok] += 1

    def idf(tok: str) -> float:
        return math.log((n_docs + 1) / (df[tok] + 1)) + 1.0

    scored = []
    for kind, svc, ev, cand_tok, bonus in candidates:
        ov = sorted(cand_tok & log_tok)
        rec = max(0.0, 1 - (t0 - ev["ts"]) / lookback)
        ov_weight = sum(idf(t) for t in ov)
        ov_norm = min(1.0, ov_weight / 3.0)
        s = min(1.0, 0.4 * rec + 0.4 * ov_norm + 0.2 * (1.0 if svc == o else 0.5) + bonus)
        scored.append(dict(type=kind, service=svc, evidence_id=ev["evidence_id"], score=round(s, 3), overlap=ov))

    behavioural_count = len(candidates)
    ext = bool(log_tok & EXTERNAL)
    has_overlap = any(h["overlap"] for h in scored)

    res_hits = sorted(log_tok & RESOURCE)
    trend_eids = _detect_pre_onset_trend(store, o, t0, lookback) if behavioural_count == 0 else []
    if behavioural_count == 0 and (res_hits or trend_eids):
        res_score = 0.75 if (res_hits and trend_eids) else 0.55
        scored.append(dict(
            type="resource_exhaustion",
            service=o,
            evidence_id=(err_ids[0] if err_ids else (trend_eids[0] if trend_eids else None)),
            score=res_score,
            overlap=res_hits,
        ))

    scored.append(dict(
        type="upstream_dependency",
        service=o,
        evidence_id=None,
        score=0.6 if (ext and not has_overlap and behavioural_count == 0) else 0.2 if ext else 0.05,
        overlap=sorted(log_tok & EXTERNAL),
    ))
    scored.sort(key=lambda h: -h["score"])

    # Always compute the deterministic baseline diagnosis first.
    det_scored = list(scored)
    det_by_key = {(h["type"], h.get("evidence_id")): h for h in det_scored}
    det_top = det_scored[0]
    det_second = det_scored[1] if len(det_scored) > 1 else {"score": 0}
    if det_top["score"] < 0.3 and not ext and not (res_hits or trend_eids):
        det_top = dict(type="unknown", service=o, evidence_id=None, score=0.1, overlap=[])
    det_root_cause_type = det_top["type"]

    def _compute_confidence(top_h: dict, second_h: dict, cand_list: list[dict], has_change_eid: bool) -> tuple[int, float, float]:
        kinds_local = {"metric"} | ({"log"} if errs else set())
        if top_h["type"] in ("code_change", "config_change") and has_change_eid:
            kinds_local.add("change")
        corr_local = len(kinds_local) / 3
        margin_local = max(0.0, min(1.0, top_h["score"] - second_h["score"]))
        c = round(100 * (0.35 * corr_local + 0.35 * top_h["score"] + 0.30 * margin_local))
        if behavioural_count >= 2:
            c = min(c, 70)
        if len(cand_list) > 1 and (top_h["score"] - second_h["score"]) <= 0.15:
            c = min(c, 60)
        if top_h["type"] == "unknown":
            c = min(c, 25)
        return c, corr_local, margin_local

    det_has_change = det_top["type"] in ("code_change", "config_change") and bool(det_top.get("evidence_id"))
    det_conf, _, _ = _compute_confidence(det_top, det_second, det_scored, det_has_change)

    overrides_blocked: list[dict] = []
    verifier_notes: list[str] = []

    def _block(otype: str, field: str, llm_val, det_val) -> None:
        rec = {
            "type": otype,
            "field": field,
            "llm_value": llm_val,
            "deterministic_value": det_val,
        }
        overrides_blocked.append(rec)
        verifier_notes.append(
            f"Override blocked ({otype}): field={field} llm_value={llm_val} deterministic_value={det_val}"
        )
        llm.record_blocked_override(rec)

    top, second = det_top, det_second
    llm_scored = llm.propose_hypotheses(store, brief, errs, commits, configs, client=llm_client)
    used_llm_ranking = False
    if llm_scored:
        # Enforce: LLM may only re-rank deterministic candidates (same type & same cited evidence).
        allowed_from_llm = []
        fake_top_evidence = False
        for h in llm_scored:
            rej_eid = h.get("rejected_evidence_id")
            key = (h["type"], h.get("evidence_id"))
            if rej_eid:
                _block("fake_evidence_id", "evidence_id", rej_eid, det_top.get("evidence_id"))
                if h["type"] == det_top["type"] and h is llm_scored[0]:
                    # Keep the fake ID stripped (None) so the verifier downgrades the unbacked claim.
                    fake_top_evidence = True
                    allowed_from_llm.append({
                        "type": h["type"],
                        "service": h.get("service") or det_top["service"],
                        "evidence_id": None,
                        "score": h["score"],
                        "overlap": list(det_top.get("overlap", [])),
                        "rationale": h.get("rationale", ""),
                    })
                continue
            if key not in det_by_key:
                _block(
                    "unlisted_candidate",
                    "hypotheses",
                    {"type": h["type"], "evidence_id": h.get("evidence_id"), "score": h.get("score")},
                    [{"type": d["type"], "evidence_id": d.get("evidence_id")} for d in det_scored],
                )
                continue
            base_cand = det_by_key[key]
            allowed_from_llm.append({
                "type": base_cand["type"],
                "service": base_cand["service"],
                "evidence_id": base_cand.get("evidence_id"),
                "score": h["score"],
                "overlap": list(base_cand.get("overlap", [])),
                "rationale": h.get("rationale", ""),
            })

        if allowed_from_llm:
            allowed_from_llm.sort(key=lambda h: -h["score"])
            cand_top = allowed_from_llm[0]
            # Enforce: deterministic 'unknown' or below-threshold cannot be overridden into an actionable cause.
            if det_root_cause_type == "unknown" and cand_top["type"] != "unknown":
                _block("unknown_override", "root_cause_type", cand_top["type"], det_root_cause_type)
            elif det_conf < CONFIDENCE_APPROVAL_THRESHOLD and cand_top["type"] != det_root_cause_type:
                _block("low_confidence_override", "root_cause_type", cand_top["type"], det_root_cause_type)
            else:
                scored = allowed_from_llm
                top = cand_top
                second = allowed_from_llm[1] if len(allowed_from_llm) > 1 else {"score": 0}
                used_llm_ranking = True
                if fake_top_evidence:
                    top = dict(top, evidence_id=None)

    metric_ids = brief.metric_evidence[:1] + brief.metric_evidence[-1:]
    chain, missing = [], []
    pat = pattern[0][0] if pattern else "n/a"
    kinds = {"metric"} | ({"log"} if errs else set())
    if top["type"] in ("code_change", "config_change"):
        trigger_eids = [top["evidence_id"]] if top.get("evidence_id") else []
        if trigger_eids:
            kinds.add("change")
        chain.append(Claim(text=f"Trigger: {top['type'].replace('_',' ')} on '{top['service']}' shortly before first anomaly "
                                f"(matching terms: {', '.join(top['overlap']) or 'none'}).", evidence_ids=trigger_eids))
        summary = f"{top['type'].replace('_',' ').title()} on '{top['service']}' broke '{o}' and propagated downstream."
    elif top["type"] == "resource_exhaustion":
        res_eids = list(dict.fromkeys(err_ids + trend_eids))
        signals = ", ".join(top["overlap"]) or "pre-onset metric ramp"
        chain.append(Claim(text=f"Trigger: resource exhaustion signals on '{o}' ({signals}); "
                                f"no behavioural change found in the {lookback}-min window.", evidence_ids=res_eids))
        summary = f"Resource exhaustion at '{o}' (no behavioural change found) degraded '{o}' and propagated downstream."
        missing += ["No container/host memory or CPU telemetry available to confirm resource saturation."]
    elif top["type"] == "upstream_dependency":
        chain.append(Claim(text=f"Trigger: external dependency failure signalled by errors ({', '.join(top['overlap'])}); "
                                f"no internal change found in the {lookback}-min window.", evidence_ids=err_ids))
        summary = f"External dependency failure at '{o}' (no internal change found) propagated downstream."
        missing += ["No change event explains the failure; vendor/gateway-side telemetry needed to confirm.",
                    "No trace data showing the outbound call to the dependency."]
    else:
        summary = f"Anomaly at '{o}' but no supported root cause found."
        missing += ["No correlated change or recognisable error signature."]
    if errs:
        chain.append(Claim(text=f"Propagation: dominant error pattern on '{o}': \"{pat}\" ({len(errs)} occurrences).", evidence_ids=err_ids))
    chain.append(Claim(text=f"Symptom: metrics deviate at '{o}' from t={t0} and spread to {', '.join(brief.affected_services[1:]) or 'no other service'}.",
                       evidence_ids=metric_ids))

    has_change_eid = top["type"] in ("code_change", "config_change") and bool(top.get("evidence_id"))
    cand_conf, corr, margin = _compute_confidence(top, second, scored, has_change_eid)
    if behavioural_count >= 2:
        missing.append(
            f"Multiple competing behavioural changes ({behavioural_count}) occurred in the "
            f"{lookback}-min window on '{o}' or its ancestors and could not be ruled out."
        )

    if used_llm_ranking and cand_conf > det_conf:
        _block("confidence_raise", "confidence", cand_conf, det_conf)
        conf = det_conf
    else:
        conf = min(cand_conf, det_conf) if used_llm_ranking else det_conf

    top_eid = top.get("evidence_id")
    top_rec = store.ledger.get(top_eid) if top_eid else None
    failure_domain, domain_eids = _classify_failure_domain(
        top["type"], log_tok, top_rec, [e for e in err_ids if e in store.ledger], top_eid if top_eid in store.ledger else None
    )
    timeline = _build_timeline(store, brief, top, errs, commits, configs)

    det_summary = summary
    llm_commentary = llm.write_summary(store, brief, top, chain, errs, commits, configs, client=llm_client)
    if llm_commentary:
        summary = llm_commentary
    return Diagnosis(root_cause_type=top["type"], service=top["service"], summary=summary, causal_chain=chain,
                     confidence=conf, confidence_breakdown=dict(corroboration=round(corr, 2), hypothesis_score=top["score"], margin=round(margin, 2)),
                     missing_evidence=missing, alternatives=scored[1:4],
                     verifier_notes=verifier_notes,
                     failure_domain=failure_domain, failure_domain_evidence_ids=domain_eids,
                     timeline=timeline,
                     deterministic_root_cause_type=det_root_cause_type,
                     deterministic_confidence=det_conf,
                     llm_commentary=llm_commentary,
                     overrides_blocked=overrides_blocked)
