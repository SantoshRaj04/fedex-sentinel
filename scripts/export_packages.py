"""Generate JSON and Markdown approval packages for every scenario in SCENARIOS.

Runs deterministically by default so exports are reproducible and make no live API calls.
Pass --live to enable Gemini LLM calls when GEMINI_API_KEY is configured.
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
from sentinel.export import export_package
from sentinel.pipeline import run_graph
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


def main(live: bool = False) -> None:
    out_dir = ROOT / "packages"
    written = 0
    with _maybe_deterministic(live):
        for name in SCENARIOS:
            db = build(name, os.path.join(tempfile.gettempdir(), f"sentinel_pkg_{name}.db"))
            result = run_graph(db)
            package = result.get("package")
            if package is None:
                print(f"skip {name}: no package (status={result.get('status')})")
                continue
            jpath, mpath = export_package(package, name, out_dir=out_dir)
            written += 1
            print(f"wrote {jpath.name}, {mpath.name} ({package.package_id}, status={package.status})")
    print(f"exported {written} package(s) to {out_dir}")


if __name__ == "__main__":
    main(live="--live" in sys.argv[1:])
