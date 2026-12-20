"""Investigator + synthesizer: generic topology traversal + temporal correlation.
Looks at what CHANGED upstream-of/at the origin just before first anomaly, and checks whether
the error text lines up with the change. Falls back to resource-exhaustion and
external-dependency signals, then unknown."""
import math
import re
import statistics
from collections import Counter
from .models import Claim, Diagnosis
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

    llm_scored = llm.propose_hypotheses(store, brief, errs, commits, configs, client=llm_client)
    if llm_scored:
        scored = llm_scored

    top, second = scored[0], scored[1] if len(scored) > 1 else {"score": 0}
    if not llm_scored and top["score"] < 0.3 and not ext and not (res_hits or trend_eids):
        top = dict(type="unknown", service=o, evidence_id=None, score=0.1, overlap=[])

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

    corr = len(kinds) / 3
    margin = max(0.0, min(1.0, top["score"] - second["score"]))
    conf = round(100 * (0.35 * corr + 0.35 * top["score"] + 0.30 * margin))
    if behavioural_count >= 2:
        conf = min(conf, 70)
        missing.append(
            f"Multiple competing behavioural changes ({behavioural_count}) occurred in the "
            f"{lookback}-min window on '{o}' or its ancestors and could not be ruled out."
        )
    if len(scored) > 1 and (top["score"] - second["score"]) <= 0.15:
        conf = min(conf, 60)
    if top["type"] == "unknown":
        conf = min(conf, 25)

    llm_summary = llm.write_summary(store, brief, top, chain, errs, commits, configs, client=llm_client)
    if llm_summary:
        summary = llm_summary
    return Diagnosis(root_cause_type=top["type"], service=top["service"], summary=summary, causal_chain=chain,
                     confidence=conf, confidence_breakdown=dict(corroboration=round(corr, 2), hypothesis_score=top["score"], margin=round(margin, 2)),
                     missing_evidence=missing, alternatives=scored[1:4])
