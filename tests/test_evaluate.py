import json

from scripts.evaluate import evaluate
from sentinel.simulator import SCENARIOS
from tests.ground_truth import GROUND_TRUTH


def test_evaluate_runs_and_returns_expected_keys(tmp_path):
    out = tmp_path / "eval_results.json"
    results = evaluate(output_path=out)

    expected_top_keys = {
        "mode",
        "scenarios",
        "detection",
        "root_cause_accuracy",
        "mean_time_to_diagnose_s",
        "mean_tool_calls",
        "citation_faithfulness",
        "mean_confidence_correct",
        "mean_confidence_incorrect",
    }
    assert expected_top_keys.issubset(results.keys())
    assert results["mode"] == "deterministic"
    assert {r["scenario"] for r in results["scenarios"]} == set(SCENARIOS)
    assert set(GROUND_TRUTH.keys()) == set(SCENARIOS)

    det = results["detection"]
    assert {"tp", "fp", "tn", "fn", "precision", "recall"}.issubset(det.keys())
    assert 0.0 <= det["precision"] <= 1.0
    assert 0.0 <= det["recall"] <= 1.0

    cf = results["citation_faithfulness"]
    assert {
        "valid_citations",
        "total_citations",
        "cited_in_ledger_fraction",
        "claims_with_evidence",
        "total_claims",
        "claims_with_evidence_fraction",
    }.issubset(cf.keys())
    assert cf["cited_in_ledger_fraction"] == 1.0
    assert out.exists()
    assert json.loads(out.read_text(encoding="utf-8")) == results
