"""Observer: robust z-score (median/MAD) against an early baseline + sustained-run rule,
so brief spikes are classed as noise. No scenario-specific logic."""
import statistics
from .models import IncidentBrief


def detect(store, sustain=5, zthr=6.0) -> IncidentBrief:
    now = store.horizon()
    split = now - 60
    topo = store.topology()
    depth = {s: i for i, s in enumerate(_topo_order(topo))}
    first = {}
    for s in topo["services"]:
        for m in store.metric_names(s):
            pts = store.get_metrics(s, m, 0, now)
            base = [p["value"] for p in pts if p["ts"] < split]
            if len(base) < 10:
                continue
            med = statistics.median(base)
            mad = statistics.median(abs(x - med) for x in base) * 1.4826
            scale = max(mad, 0.05 * abs(med), 1e-3)
            run = []
            for p in pts:
                if p["ts"] < split:
                    continue
                run = run + [p] if (p["value"] - med) / scale > zthr else []
                if len(run) >= sustain:
                    cur = first.get(s)
                    if cur is None or run[0]["ts"] < cur["ts"]:
                        first[s] = run[0]
                    break
    if not first:
        return IncidentBrief(is_incident=False, severity="none",
                             reason="No sustained deviation from baseline; any spikes were transient noise.")
    origin = min(first, key=lambda s: (first[s]["ts"], depth[s]))
    n = len(first)
    return IncidentBrief(
        is_incident=True, severity="high" if n >= 3 else "medium" if n == 2 else "low",
        origin_service=origin, affected_services=sorted(first, key=lambda s: depth[s]),
        first_anomaly_ts=first[origin]["ts"],
        metric_evidence=[first[s]["evidence_id"] for s in sorted(first, key=lambda s: depth[s])],
        reason=f"Sustained anomaly in {n} service(s); earliest deviation at '{origin}'.")


def _topo_order(topo):
    ups = {s: set() for s in topo["services"]}
    for u, d in topo["edges"]:
        ups[d].add(u)
    order, seen = [], set()
    def visit(s):
        if s in seen: return
        seen.add(s)
        for u in sorted(ups[s]): visit(u)
        order.append(s)
    for s in topo["services"]: visit(s)
    return order
