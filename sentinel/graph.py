"""LangGraph StateGraph reconstruction of the read-only incident diagnosis pipeline.

Topology:
    START -> sanitize -> observe -> [noise -> END | investigate -> verify -> report -> END]
"""
from typing import Literal, Optional

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from .detector import detect
from .investigator import investigate
from .models import Diagnosis, IncidentBrief
from .security import redact, wrap_untrusted
from .store import ReadOnlyStore
from .verifier import verify


class SentinelState(BaseModel):
    db_path: str
    user_context: str = ""
    sanitized_context: str = ""
    status: Literal["pending", "sanitized", "noise", "incident", "verified", "reported"] = "pending"
    brief: Optional[IncidentBrief] = None
    diagnosis: Optional[Diagnosis] = None
    trace: list[dict] = Field(default_factory=list)
    ledger_size: int = 0
    report: Optional[dict] = None


def _resolve_store(bound_store: Optional[ReadOnlyStore], config: Optional[RunnableConfig]) -> ReadOnlyStore:
    if bound_store is not None:
        return bound_store
    configurable = (config or {}).get("configurable") or {}
    store = configurable.get("store")
    if isinstance(store, ReadOnlyStore):
        return store
    raise RuntimeError(
        "A ReadOnlyStore must be supplied via build_graph(store) or config['configurable']['store']."
    )


def route_after_observe(state: SentinelState) -> Literal["investigate", "noise"]:
    if state.brief is None or not state.brief.is_incident:
        return "noise"
    return "investigate"


def build_graph(store: Optional[ReadOnlyStore] = None):
    def sanitize_node(state: SentinelState) -> dict:
        sanitized = wrap_untrusted(redact(state.user_context)) if state.user_context else ""
        return {
            "sanitized_context": sanitized,
            "status": "sanitized",
            "trace": [],
            "ledger_size": 0,
        }

    def observe_node(state: SentinelState, config: RunnableConfig) -> dict:
        st = _resolve_store(store, config)
        brief = detect(st)
        return {
            "brief": brief,
            "status": "incident" if brief.is_incident else "noise",
            "trace": list(st.trace),
            "ledger_size": len(st.ledger),
        }

    def investigate_node(state: SentinelState, config: RunnableConfig) -> dict:
        st = _resolve_store(store, config)
        diagnosis = investigate(st, state.brief)
        return {
            "diagnosis": diagnosis,
            "trace": list(st.trace),
            "ledger_size": len(st.ledger),
        }

    def verify_node(state: SentinelState, config: RunnableConfig) -> dict:
        st = _resolve_store(store, config)
        diagnosis = verify(state.diagnosis, st)
        return {
            "diagnosis": diagnosis,
            "status": "verified",
            "trace": list(st.trace),
            "ledger_size": len(st.ledger),
        }

    def report_node(state: SentinelState, config: RunnableConfig) -> dict:
        st = _resolve_store(store, config)
        report = {
            "brief": state.brief,
            "diagnosis": state.diagnosis,
            "trace": list(st.trace),
            "ledger_size": len(st.ledger),
            "status": "reported",
        }
        return {
            "status": "reported",
            "trace": list(st.trace),
            "ledger_size": len(st.ledger),
            "report": report,
        }

    builder = StateGraph(SentinelState)
    builder.add_node("sanitize", sanitize_node)
    builder.add_node("observe", observe_node)
    builder.add_node("investigate", investigate_node)
    builder.add_node("verify", verify_node)
    builder.add_node("report", report_node)

    builder.add_edge(START, "sanitize")
    builder.add_edge("sanitize", "observe")
    builder.add_conditional_edges(
        "observe",
        route_after_observe,
        {
            "noise": END,
            "investigate": "investigate",
        },
    )
    builder.add_edge("investigate", "verify")
    builder.add_edge("verify", "report")
    builder.add_edge("report", END)

    return builder.compile()


def run_graph(db_path: str, user_context: str = "") -> dict:
    store = ReadOnlyStore(db_path)
    try:
        app = build_graph(store)
        result = app.invoke(SentinelState(db_path=db_path, user_context=user_context))
    finally:
        store._c.close()
    if isinstance(result, SentinelState):
        return {
            "brief": result.brief,
            "diagnosis": result.diagnosis,
            "trace": result.trace,
            "ledger_size": result.ledger_size,
            "status": result.status,
        }
    return {
        "brief": result.get("brief"),
        "diagnosis": result.get("diagnosis"),
        "trace": result.get("trace", []),
        "ledger_size": result.get("ledger_size", 0),
        "status": result.get("status"),
    }
