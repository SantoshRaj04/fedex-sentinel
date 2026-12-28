import ast
import json
from pathlib import Path
import re

import pytest

from sentinel import audit, llm
from sentinel.config import CONFIDENCE_APPROVAL_THRESHOLD
from sentinel.detector import detect
from sentinel.export import export_package
from sentinel.graph import build_graph, run_graph
from sentinel.investigator import investigate
from sentinel.pipeline import run
from sentinel.remediation import recommend
from sentinel.simulator import SCENARIOS, build
from sentinel.store import ReadOnlyStore
from sentinel.verifier import verify

ROOT = Path(__file__).resolve().parent.parent
SENTINEL_DIR = ROOT / "sentinel"


@pytest.fixture
def world(tmp_path):
    return lambda s: build(s, str(tmp_path / f"{s}.db"))


@pytest.fixture(autouse=True)
def deterministic_mode(monkeypatch):
    monkeypatch.setattr(llm, "_get_api_key", lambda: None)
    monkeypatch.setattr(llm, "load_dotenv", lambda **kwargs: False)


# (a) every incident scenario above the confidence threshold has non-empty risks,
#     expected_impact, validation_plan, and rollback_plan
@pytest.mark.parametrize("scn", [s for s in SCENARIOS if s != "noise"])
def test_above_threshold_packages_are_complete(world, scn):
    r = run_graph(world(scn))
    diag = r["diagnosis"]
    pkg = r["package"]
    assert pkg is not None
    assert diag.timeline == sorted(diag.timeline, key=lambda e: e.ts)
    if diag.root_cause_type != "unknown" and diag.confidence >= CONFIDENCE_APPROVAL_THRESHOLD:
        assert pkg.status == "awaiting_human_approval"
        assert pkg.risks and all(pkg.risks)
        assert pkg.expected_impact.strip()
        assert pkg.validation_plan.metrics_to_watch
        assert pkg.validation_plan.baseline_values
        assert pkg.validation_plan.success_criteria
        assert pkg.validation_plan.observation_minutes > 0
        assert pkg.rollback_plan and all(pkg.rollback_plan)
        assert pkg.allowed_decisions == ["approve", "reject", "send_back"]


# (b) low-confidence or unknown scenarios return investigation_only with no proposed fix
def test_low_confidence_or_unknown_is_investigation_only(world):
    # Unknown scenario from simulator
    r_unk = run_graph(world("traffic_spike"))
    assert r_unk["diagnosis"].root_cause_type == "unknown"
    assert r_unk["package"].status == "investigation_only"
    assert r_unk["package"].action_type == "investigate_only"
    assert r_unk["package"].what_we_do_not_know

    # Forced low confidence on a known root_cause_type
    db = world("bad_commit")
    st = ReadOnlyStore(db)
    try:
        brief = detect(st)
        diag = verify(investigate(st, brief), st)
        diag.confidence = CONFIDENCE_APPROVAL_THRESHOLD - 1
        pkg = recommend(st, brief, diag)
    finally:
        st._c.close()

    assert pkg.status == "investigation_only"
    assert pkg.action_type == "investigate_only"
    assert pkg.rollback_plan == ["No change proposed; no rollback required."]
    assert any("below the approval threshold" in item for item in pkg.what_we_do_not_know)


# (c) every evidence_id in a package exists in the ledger
@pytest.mark.parametrize("scn", [s for s in SCENARIOS if s != "noise"])
def test_every_package_evidence_id_in_ledger(world, scn):
    db = world(scn)
    st = ReadOnlyStore(db)
    try:
        brief = detect(st)
        diag = verify(investigate(st, brief), st)
        pkg = recommend(st, brief, diag)
        ledger_keys = set(st.ledger.keys())
    finally:
        st._c.close()

    assert pkg.evidence_ids
    missing = [eid for eid in pkg.evidence_ids if eid not in ledger_keys]
    assert missing == []
    for eid in diag.failure_domain_evidence_ids:
        assert eid in ledger_keys
    for ev in diag.timeline:
        if ev.evidence_id is not None:
            assert ev.evidence_id in ledger_keys


# (d) noise produces no package
def test_noise_produces_no_package(world):
    db = world("noise")
    r_graph = run_graph(db)
    r_pipe = run(db)
    assert r_graph["brief"].is_incident is False
    assert r_graph["package"] is None
    assert r_graph["status"] == "noise"
    assert r_pipe["package"] is None
    assert r_pipe["status"] == "noise"


# (e) scan sentinel/ for any function or tool that writes to the platform DB or executes commands
def test_no_write_or_exec_capabilities_in_sentinel():
    forbidden_imports = {"subprocess", "pty", "paramiko"}
    forbidden_call_names = {"eval", "exec", "system", "popen"}
    forbidden_func_names = {
        "execute",
        "apply",
        "apply_fix",
        "execute_fix",
        "run_command",
        "shell",
        "write_db",
        "revert_commit",
        "rollback",
        "deploy",
        "scale_service",
    }
    sql_write_rx = re.compile(r"\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|DROP\s+TABLE|ALTER\s+TABLE|CREATE\s+TABLE)\b", re.I)

    for py_file in sorted(SENTINEL_DIR.glob("*.py")):
        src = py_file.read_text(encoding="utf-8-sig")
        tree = ast.parse(src, filename=str(py_file))

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_imports, f"{py_file.name}: forbidden import {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden_imports, f"{py_file.name}: forbidden import {node.module}"
            elif isinstance(node, ast.FunctionDef):
                assert node.name not in forbidden_func_names, f"{py_file.name}: forbidden function {node.name}"
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    assert node.func.id not in forbidden_call_names, f"{py_file.name}: forbidden call {node.func.id}"
                elif isinstance(node.func, ast.Attribute) and node.func.attr in {"system", "popen", "execv", "execl"}:
                    raise AssertionError(f"{py_file.name}: forbidden call {node.func.attr}")

        if py_file.name != "simulator.py":
            assert not sql_write_rx.search(src), f"{py_file.name}: contains SQL write statement"

    # Graph ends strictly at approval_gate -> END (no node after it, no execute node)
    g = build_graph().get_graph()
    assert "execute" not in g.nodes
    assert "apply" not in g.nodes
    assert "approval_gate" in g.nodes
    outgoing = [e.target for e in g.edges if e.source == "approval_gate"]
    assert outgoing == ["__end__"]


# (f) audit.record_decision writes only the audit file and accepts all 3 decisions
def test_audit_record_decision_accepts_all_three_and_isolates_db(tmp_path):
    audit_src = (SENTINEL_DIR / "audit.py").read_text(encoding="utf-8")
    for forbidden in ("sqlite3", "ReadOnlyStore", "pipeline", "graph", "subprocess"):
        assert forbidden not in audit_src

    log_path = tmp_path / "audit" / "decisions.jsonl"
    for decision in ("approve", "reject", "send_back"):
        entry = audit.record_decision(
            package_id="pkg-test123456",
            decision=decision,
            reviewer="alice@example.com",
            note="Reviewed with token=secret123",
            audit_path=log_path,
        )
        assert entry["decision"] == decision
        assert "alice@example.com" not in entry["reviewer"]
        assert "secret123" not in entry["note"]

    lines = log_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 3
    parsed = [json.loads(line) for line in lines]
    assert [p["decision"] for p in parsed] == ["approve", "reject", "send_back"]

    with pytest.raises(ValueError):
        audit.record_decision("pkg-test123456", "execute", "reviewer", audit_path=log_path)


# (g) JSON and Markdown exports exist and contain the same package_id
def test_export_json_and_markdown_share_package_id(world, tmp_path):
    r = run_graph(world("bad_commit"))
    pkg = r["package"]
    jpath, mpath = export_package(pkg, "sample_pkg", out_dir=tmp_path)
    assert jpath.exists() and mpath.exists()
    data = json.loads(jpath.read_text(encoding="utf-8"))
    md = mpath.read_text(encoding="utf-8")
    assert data["package_id"] == pkg.package_id
    assert pkg.package_id in md
    assert data["status"] in md
    assert data["failure_domain"] in md


def test_usage_totals_logged_in_run_config(world):
    r = run_graph(world("bad_commit"))
    usage = r["usage"]
    assert usage["llm_calls"] == 0
    assert usage["input_tokens"] == 0
    assert usage["output_tokens"] == 0
    assert usage["tool_calls"] == len(r["trace"])
    cfg = json.loads((ROOT / "config" / "run_config.json").read_text(encoding="utf-8"))
    for key in ("model", "temperature", "seed", "prompt_hash", "usage"):
        assert key in cfg
    assert cfg["usage"]["tool_calls"] == len(r["trace"])
