"""Anti-hallucination: every cited evidence_id must exist in the tool-output ledger."""
from .models import Diagnosis


def verify(diag: Diagnosis, store) -> Diagnosis:
    penalty = 0
    for c in diag.causal_chain:
        bad = [e for e in c.evidence_ids if e not in store.ledger]
        if bad or not c.evidence_ids:
            diag.verifier_notes.append(f"Unbacked claim downgraded: '{c.text[:60]}...' missing {bad or 'any evidence'}")
            c.evidence_ids = [e for e in c.evidence_ids if e in store.ledger]
            penalty += 25
    diag.confidence = max(0, diag.confidence - penalty)
    if not diag.verifier_notes:
        diag.verifier_notes.append("All cited evidence_ids found in the tool-output ledger.")
    return diag
