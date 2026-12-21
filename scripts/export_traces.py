import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sentinel.simulator import build, SCENARIOS
from sentinel.pipeline import run_graph

out = Path("traces"); out.mkdir(exist_ok=True)
dump = lambda x: x.model_dump() if hasattr(x, "model_dump") else x
for name in SCENARIOS:
    db = build(name, os.path.join(tempfile.gettempdir(), f"sentinel_{name}.db"))
    r = run_graph(db)
    (out / f"{name}.json").write_text(
        json.dumps({k: dump(v) for k, v in r.items()}, indent=2, default=str), encoding="utf-8")
print("saved", len(list(out.glob("*.json"))), "traces")
