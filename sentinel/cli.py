import sys, tempfile, os
from .simulator import build, SCENARIOS
from .pipeline import run


def show(name):
    path = build(name, os.path.join(tempfile.gettempdir(), f"sentinel_{name}.db"))
    r = run(path); b, d = r["brief"], r["diagnosis"]
    print(f"\n=== scenario: {name} ===\nIncident: {b.is_incident} | severity: {b.severity} | {b.reason}")
    if d:
        print(f"Root cause: {d.root_cause_type} @ {d.service}\n{d.summary}\nConfidence: {d.confidence}% {d.confidence_breakdown}")
        for c in d.causal_chain: print(f"  - {c.text}  {c.evidence_ids}")
        for m in d.missing_evidence: print(f"  ? missing: {m}")
        print("  verifier:", d.verifier_notes)
    print(f"Read-only tool calls: {len(r['trace'])}")


if __name__ == "__main__":
    for n in (SCENARIOS if len(sys.argv) < 2 or sys.argv[1] == "--all" else sys.argv[1:]):
        show(n)
