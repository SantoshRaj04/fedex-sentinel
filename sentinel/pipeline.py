from . import llm
from .detector import detect
from .investigator import investigate
from .remediation import recommend
from .store import ReadOnlyStore
from .verifier import verify


def run(db_path: str) -> dict:
    llm.start_run_usage()
    store = ReadOnlyStore(db_path)
    try:
        brief = detect(store)
        if brief.is_incident:
            diag = verify(investigate(store, brief), store)
            package = recommend(store, brief, diag)
            status = package.status
        else:
            diag = None
            package = None
            status = "noise"
        usage = llm.finalize_run_usage(tool_calls=len(store.trace))
        return {
            "brief": brief,
            "diagnosis": diag,
            "package": package,
            "trace": store.trace,
            "ledger_size": len(store.ledger),
            "status": status,
            "usage": usage,
        }
    finally:
        store._c.close()


def run_graph(db_path: str) -> dict:
    from .graph import run_graph as _run_graph
    return _run_graph(db_path)
