"""Read-only evidence boundary. The ONLY component that touches the platform data.

* SQLite opened with mode=ro + PRAGMA query_only  -> writes fail at the driver level
* No write / exec method exists on this class
* Every returned record gets an evidence_id and is kept in a ledger for the verifier
* All text is redacted before leaving this layer
"""
import sqlite3
from .security import redact

READ_ONLY_TOOLS = ("topology", "horizon", "get_metrics", "query_logs",
                   "get_recent_commits", "get_config", "metric_names")


class ReadOnlyStore:
    def __init__(self, path: str):
        self._c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        self._c.row_factory = sqlite3.Row
        self._c.execute("PRAGMA query_only=ON")
        self.ledger: dict[str, dict] = {}
        self.trace: list[dict] = []

    def _q(self, tool, args, sql, params, kind, key):
        self.trace.append({"tool": tool, "args": args})
        out = []
        for r in self._c.execute(sql, params):
            d = {k: (redact(v) if isinstance(v, str) else v) for k, v in dict(r).items()}
            d["evidence_id"] = f"{kind}:{d[key]}"
            self.ledger[d["evidence_id"]] = d
            out.append(d)
        return out

    def topology(self):
        rows = self._c.execute("SELECT upstream, downstream FROM topology").fetchall()
        edges = [(r[0], r[1]) for r in rows]
        services = sorted({s for e in edges for s in e})
        return {"edges": edges, "services": services}

    def horizon(self):
        return self._c.execute("SELECT MAX(ts) FROM metrics").fetchone()[0]

    def metric_names(self, service):
        return [r[0] for r in self._c.execute(
            "SELECT DISTINCT metric FROM metrics WHERE service=?", (service,))]

    def get_metrics(self, service, metric, start, end):
        return self._q("get_metrics", dict(service=service, metric=metric, start=start, end=end),
                       "SELECT * FROM metrics WHERE service=? AND metric=? AND ts BETWEEN ? AND ? ORDER BY ts",
                       (service, metric, start, end), "metric", "id")

    def query_logs(self, service, start, end, level=None, pattern=None):
        sql = "SELECT * FROM logs WHERE service=? AND ts BETWEEN ? AND ?"
        p = [service, start, end]
        if level:
            sql += " AND level=?"; p.append(level)
        if pattern:
            sql += " AND message LIKE ?"; p.append(f"%{pattern}%")
        return self._q("query_logs", dict(service=service, start=start, end=end, level=level, pattern=pattern),
                       sql + " ORDER BY ts", p, "log", "id")

    def get_recent_commits(self, service, start, end):
        return self._q("get_recent_commits", dict(service=service, start=start, end=end),
                       "SELECT * FROM commits WHERE service=? AND ts BETWEEN ? AND ? ORDER BY ts",
                       (service, start, end), "commit", "sha")

    def get_config(self, service, start=0, end=10**9):
        return self._q("get_config", dict(service=service, start=start, end=end),
                       "SELECT * FROM config_changes WHERE service=? AND ts BETWEEN ? AND ? ORDER BY ts",
                       (service, start, end), "config", "id")
