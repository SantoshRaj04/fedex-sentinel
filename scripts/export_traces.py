"""Export full redacted LangGraph traces (including approval packages) for every scenario.

Runs deterministically by default so exports are reproducible and make no live API calls.
Pass --live to enable Gemini LLM calls when GEMINI_API_KEY is configured.
"""
from contextlib import contextmanager
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sentinel import llm as sentinel_llm
from sentinel.export import to_redacted_dict
from sentinel.pipeline import run_graph
from sentinel.security import redact
from sentinel.simulator import SCENARIOS, build


@contextmanager
def _maybe_deterministic(live: bool):
    if live:
        yield
        return
    orig_get_key = sentinel_llm._get_api_key
    orig_load_dotenv = sentinel_llm.load_dotenv
    sentinel_llm._get_api_key = lambda: None
    sentinel_llm.load_dotenv = lambda **kwargs: False
    try:
        yield
    finally:
        sentinel_llm._get_api_key = orig_get_key
        sentinel_llm.load_dotenv = orig_load_dotenv


def _dump(obj):
    if obj is None:
        return None
    if hasattr(obj, "model_dump"):
        return to_redacted_dict(obj)
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, list):
        return [_dump(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _dump(v) for k, v in obj.items()}
    return obj


def main(live: bool = False) -> None:
    out = ROOT / "traces"
    out.mkdir(parents=True, exist_ok=True)
    with _maybe_deterministic(live):
        for name in SCENARIOS:
            db = build(name, os.path.join(tempfile.gettempdir(), f"sentinel_{name}.db"))
            r = run_graph(db)
            payload = {
                "brief": _dump(r.get("brief")),
                "diagnosis": _dump(r.get("diagnosis")),
                "package": _dump(r.get("package")),
                "trace": _dump(r.get("trace", [])),
                "ledger_size": r.get("ledger_size", 0),
                "status": r.get("status"),
                "usage": r.get("usage", {}),
            }
            (out / f"{name}.json").write_text(
                json.dumps(payload, indent=2, default=str),
                encoding="utf-8",
            )
    print("saved", len(list(out.glob("*.json"))), "traces")


if __name__ == "__main__":
    main(live="--live" in sys.argv[1:])
