from .store import ReadOnlyStore
from .detector import detect
from .investigator import investigate
from .verifier import verify


def run(db_path: str) -> dict:
    store = ReadOnlyStore(db_path)
    try:
        brief = detect(store)
        diag = verify(investigate(store, brief), store) if brief.is_incident else None
        return {"brief": brief, "diagnosis": diag, "trace": store.trace, "ledger_size": len(store.ledger)}
    finally:
        store._c.close()


def run_graph(db_path: str) -> dict:
    from .graph import run_graph as _run_graph
    return _run_graph(db_path)
