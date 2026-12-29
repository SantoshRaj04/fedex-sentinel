"""Level 2 demo: prints readable approval package reports for three representative cases.

Cases:
    1. Multi-hop code change (`bad_commit_in_ancestor`)
    2. Low-confidence abstention (`traffic_spike`)
    3. Noise (`noise`)

Runs deterministically by default (no live API calls). Pass --live to enable Gemini.
"""
from contextlib import contextmanager
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sentinel import llm as sentinel_llm
from sentinel.export import render_markdown, to_redacted_dict
from sentinel.pipeline import run_graph
from sentinel.simulator import build

DEMO_SCENARIOS = [
    ("Multi-hop code change", "bad_commit_in_ancestor"),
    ("Low-confidence abstention", "traffic_spike"),
    ("Noise (no incident)", "noise"),
]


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


def main(live: bool = False) -> None:
    with _maybe_deterministic(live):
        for label, scenario in DEMO_SCENARIOS:
            print("=" * 78)
            print(f"DEMO CASE: {label} ({scenario})")
            print("=" * 78)
            db = build(scenario, os.path.join(tempfile.gettempdir(), f"sentinel_demo2_{scenario}.db"))
            result = run_graph(db)
            brief = result["brief"]
            pkg = result["package"]
            usage = result["usage"]

            print(
                f"Incident: {brief.is_incident} | Severity: {brief.severity} | "
                f"Graph status: {result['status']}"
            )
            print(
                f"Usage: llm_calls={usage['llm_calls']}, "
                f"input_tokens={usage['input_tokens']}, "
                f"output_tokens={usage['output_tokens']}, "
                f"tool_calls={usage['tool_calls']}\n"
            )

            if pkg is None:
                print("No incident detected. No approval package generated.")
                print(f"Reason: {brief.reason}\n")
                continue

            print("BANNER: Agent stopped at the human approval gate. No changes have been applied.\n")
            print(render_markdown(to_redacted_dict(pkg)))


if __name__ == "__main__":
    main(live="--live" in sys.argv[1:])
