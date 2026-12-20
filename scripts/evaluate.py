"""Evaluate Sentinel's LangGraph pipeline across all scenarios in deterministic mode.

Usage:
    python scripts/evaluate.py
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sentinel import graph as sentinel_graph
from sentinel import llm as sentinel_llm
from sentinel.pipeline import run_graph
from sentinel.simulator import SCENARIOS, build
from sentinel.store import ReadOnlyStore
from tests.ground_truth import GROUND_TRUTH

DEFAULT_OUTPUT_PATH = ROOT / "eval_results.json"


@contextmanager
def _deterministic_llm():
    """Disable LLM calls so evaluation always runs deterministically."""
    orig_get_key = sentinel_llm._get_api_key
    orig_load_dotenv = sentinel_llm.load_dotenv
    sentinel_llm._get_api_key = lambda: None
    sentinel_llm.load_dotenv = lambda **kwargs: False
    try:
        yield
    finally:
        sentinel_llm._get_api_key = orig_get_key
        sentinel_llm.load_dotenv = orig_load_dotenv


@contextmanager
def _capture_ledger_keys():
    """Capture the exact ReadOnlyStore.ledger keys produced during run_graph()."""
    captured: dict[str, set[str]] = {"keys": set()}
    orig_store_cls = sentinel_graph.ReadOnlyStore

    def _factory(path: str):
        store = orig_store_cls(path)
        captured["ledger_ref"] = store.ledger
        return store

    sentinel_graph.ReadOnlyStore = _factory
    try:
        yield captured
    finally:
        sentinel_graph.ReadOnlyStore = orig_store_cls
        if "ledger_ref" in captured:
            captured["keys"] = set(captured["ledger_ref"].keys())


def _safe_div(num: float, den: float) -> Optional[float]:
    return round(num / den, 4) if den > 0 else None


def evaluate(output_path: Optional[Path] = None) -> dict:
    out_file = Path(output_path) if output_path is not None else DEFAULT_OUTPUT_PATH
    rows = []

    tp = fp = tn = fn = 0
    correct_rc = 0
    total_incidents_gt = 0

    total_citations = 0
    valid_citations = 0
    total_claims = 0
    claims_with_evidence = 0

    correct_confs = []
    incorrect_confs = []

    with _deterministic_llm():
        with tempfile.TemporaryDirectory(prefix="sentinel_eval_") as tmp_dir:
            for name in SCENARIOS:
                gt = GROUND_TRUTH[name]
                db_path = build(name, os.path.join(tmp_dir, f"{name}.db"))

                with _capture_ledger_keys() as cap:
                    t0 = time.perf_counter()
                    res = run_graph(db_path)
                    elapsed_s = time.perf_counter() - t0

                ledger_keys = cap["keys"]
                brief = res["brief"]
                diag = res["diagnosis"]
                pred_inc = bool(brief.is_incident)
                gt_inc = bool(gt["is_incident"])

                if gt_inc and pred_inc:
                    tp += 1
                elif not gt_inc and pred_inc:
                    fp += 1
                elif not gt_inc and not pred_inc:
                    tn += 1
                else:
                    fn += 1

                rc_correct = None
                pred_type = diag.root_cause_type if diag else None
                pred_service = diag.service if diag else None
                conf = diag.confidence if diag else None

                if gt_inc:
                    total_incidents_gt += 1
                    rc_correct = (
                        diag is not None
                        and pred_type == gt["root_cause_type"]
                        and pred_service == gt["service"]
                    )
                    if rc_correct:
                        correct_rc += 1
                        correct_confs.append(conf)
                    elif conf is not None:
                        incorrect_confs.append(conf)

                scn_claims = len(diag.causal_chain) if diag else 0
                scn_claims_with_ev = 0
                scn_citations = 0
                scn_valid_citations = 0
                if diag:
                    for claim in diag.causal_chain:
                        if claim.evidence_ids:
                            scn_claims_with_ev += 1
                        for eid in claim.evidence_ids:
                            scn_citations += 1
                            if eid in ledger_keys:
                                scn_valid_citations += 1

                total_claims += scn_claims
                claims_with_evidence += scn_claims_with_ev
                total_citations += scn_citations
                valid_citations += scn_valid_citations

                rows.append(
                    {
                        "scenario": name,
                        "gt_is_incident": gt_inc,
                        "pred_is_incident": pred_inc,
                        "gt_root_cause_type": gt["root_cause_type"],
                        "pred_root_cause_type": pred_type,
                        "gt_service": gt["service"],
                        "pred_service": pred_service,
                        "root_cause_correct": rc_correct,
                        "confidence": conf,
                        "latency_s": round(elapsed_s, 4),
                        "tool_calls": len(res["trace"]),
                        "ledger_size": res["ledger_size"],
                        "claims": scn_claims,
                        "claims_with_evidence": scn_claims_with_ev,
                        "citations": scn_citations,
                        "valid_citations": scn_valid_citations,
                        "status": res["status"],
                    }
                )

    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    rc_accuracy = _safe_div(correct_rc, total_incidents_gt)
    mean_time_s = round(statistics.mean(r["latency_s"] for r in rows), 4) if rows else 0.0
    mean_tool_calls = round(statistics.mean(r["tool_calls"] for r in rows), 2) if rows else 0.0
    cited_in_ledger_rate = _safe_div(valid_citations, total_citations)
    claims_with_ev_rate = _safe_div(claims_with_evidence, total_claims)
    mean_conf_correct = round(statistics.mean(correct_confs), 2) if correct_confs else None
    mean_conf_incorrect = round(statistics.mean(incorrect_confs), 2) if incorrect_confs else None

    results = {
        "mode": "deterministic",
        "scenarios": rows,
        "detection": {
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn,
            "precision": precision,
            "recall": recall,
        },
        "root_cause_accuracy": rc_accuracy,
        "mean_time_to_diagnose_s": mean_time_s,
        "mean_tool_calls": mean_tool_calls,
        "citation_faithfulness": {
            "valid_citations": valid_citations,
            "total_citations": total_citations,
            "cited_in_ledger_fraction": cited_in_ledger_rate,
            "claims_with_evidence": claims_with_evidence,
            "total_claims": total_claims,
            "claims_with_evidence_fraction": claims_with_ev_rate,
        },
        "mean_confidence_correct": mean_conf_correct,
        "mean_confidence_incorrect": mean_conf_incorrect,
    }

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


def print_report(results: dict) -> None:
    header = (
        f"{'Scenario':<18} {'Inc(GT/P)':<10} {'GT Type@Svc':<28} "
        f"{'Pred Type@Svc':<28} {'OK':<5} {'Conf':<5} {'Tools':<6} {'Time(s)':<8}"
    )
    print(header)
    print("-" * len(header))
    for r in results["scenarios"]:
        inc = f"{'T' if r['gt_is_incident'] else 'F'}/{'T' if r['pred_is_incident'] else 'F'}"
        gt_lbl = f"{r['gt_root_cause_type'] or '-'}@{r['gt_service'] or '-'}"
        pr_lbl = f"{r['pred_root_cause_type'] or '-'}@{r['pred_service'] or '-'}"
        ok = "-" if r["root_cause_correct"] is None else ("YES" if r["root_cause_correct"] else "NO")
        conf = "-" if r["confidence"] is None else str(r["confidence"])
        print(
            f"{r['scenario']:<18} {inc:<10} {gt_lbl:<28} {pr_lbl:<28} "
            f"{ok:<5} {conf:<5} {r['tool_calls']:<6} {r['latency_s']:<8.4f}"
        )

    det = results["detection"]
    cf = results["citation_faithfulness"]
    print("\nSummary (deterministic mode)")
    print(f"  Detection precision/recall : {det['precision']} / {det['recall']} (TP={det['tp']}, FP={det['fp']}, TN={det['tn']}, FN={det['fn']})")
    print(f"  Root cause accuracy        : {results['root_cause_accuracy']}")
    print(f"  Mean time to diagnose (s)  : {results['mean_time_to_diagnose_s']}")
    print(f"  Mean tool calls            : {results['mean_tool_calls']}")
    print(
        f"  Citation faithfulness      : {cf['cited_in_ledger_fraction']} in ledger "
        f"({cf['valid_citations']}/{cf['total_citations']}), "
        f"{cf['claims_with_evidence_fraction']} claims backed "
        f"({cf['claims_with_evidence']}/{cf['total_claims']})"
    )
    print(
        f"  Mean confidence (ok / bad) : {results['mean_confidence_correct']} / "
        f"{results['mean_confidence_incorrect']}"
    )


if __name__ == "__main__":
    res = evaluate()
    print_report(res)
    print(f"\nSaved results to {DEFAULT_OUTPUT_PATH}")
