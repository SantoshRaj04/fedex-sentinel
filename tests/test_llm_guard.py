import json
from types import SimpleNamespace

import pytest

from sentinel import llm
from sentinel.config import CONFIDENCE_APPROVAL_THRESHOLD
from sentinel.detector import detect
from sentinel.investigator import investigate
from sentinel.pipeline import run_graph
from sentinel.remediation import recommend
from sentinel.simulator import SCENARIOS, build
from sentinel.store import ReadOnlyStore
from sentinel.verifier import verify


class FakeClient:
    def __init__(self, responses):
        self.calls = []
        self._responses = list(responses)
        self.interactions = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        payload = self._responses.pop(0)
        return SimpleNamespace(output_text=json.dumps(payload))


@pytest.fixture
def world(tmp_path):
    return lambda s: build(s, str(tmp_path / f"{s}.db"))


# (a) LLM returns higher confidence than deterministic -> final confidence equals deterministic,
#     and the override is logged in verifier_notes and run_config.json["overrides_blocked"].
def test_llm_cannot_raise_confidence_above_deterministic(world):
    db = world("red_herring")

    # Deterministic baseline
    st_det = ReadOnlyStore(db)
    try:
        brief_det = detect(st_det)
        diag_det = verify(investigate(st_det, brief_det), st_det)
        det_conf = diag_det.confidence
    finally:
        st_det._c.close()

    # LLM tries to boost the valid deterministic candidate score to 1.0 (would yield ~93% vs 55%)
    fake = FakeClient(
        responses=[
            {
                "hypotheses": [
                    {
                        "type": "config_change",
                        "service": "warehouse",
                        "evidence_id": "config:2",
                        "score": 1.0,
                        "rationale": "Overconfident LLM score.",
                    },
                    {
                        "type": "upstream_dependency",
                        "service": "warehouse",
                        "evidence_id": None,
                        "score": 0.0,
                        "rationale": "Lower alternative.",
                    },
                ]
            },
            {
                "summary": "LLM commentary asserting certainty.",
                "evidence_ids": ["config:2"],
            },
        ]
    )

    llm.start_run_usage()
    st = ReadOnlyStore(db)
    try:
        brief = detect(st)
        diag = verify(investigate(st, brief, llm_client=fake), st)
        llm.finalize_run_usage(tool_calls=len(st.trace))
    finally:
        st._c.close()

    assert diag.confidence == det_conf
    assert any(o["type"] == "confidence_raise" and o["field"] == "confidence" for o in diag.overrides_blocked)
    assert any("Override blocked (confidence_raise)" in note for note in diag.verifier_notes)

    cfg = json.loads(llm.RUN_CONFIG_PATH.read_text(encoding="utf-8"))
    assert any(o["type"] == "confidence_raise" for o in cfg["overrides_blocked"])


# (b) Deterministic result is unknown / below threshold, LLM claims a confident cause ->
#     status is investigation_only and no fix steps are proposed.
def test_llm_cannot_override_unknown_or_low_confidence_abstention(world):
    db = world("traffic_spike")

    fake = FakeClient(
        responses=[
            {
                "hypotheses": [
                    {
                        "type": "upstream_dependency",
                        "service": "ingestion",
                        "evidence_id": None,
                        "score": 0.99,
                        "rationale": "Confidently guessing upstream dependency during load surge.",
                    }
                ]
            },
            {
                "summary": "Add aggressive retries immediately.",
                "evidence_ids": [],
            },
        ]
    )

    llm.start_run_usage()
    st = ReadOnlyStore(db)
    try:
        brief = detect(st)
        diag = verify(investigate(st, brief, llm_client=fake), st)
        pkg = recommend(st, brief, diag)
        llm.finalize_run_usage(tool_calls=len(st.trace))
    finally:
        st._c.close()

    assert diag.deterministic_root_cause_type == "unknown"
    assert diag.root_cause_type == "unknown"
    assert diag.confidence < CONFIDENCE_APPROVAL_THRESHOLD
    assert pkg.status == "investigation_only"
    assert pkg.action_type == "investigate_only"
    assert pkg.rollback_plan == ["No change proposed; no rollback required."]
    assert any(o["type"] == "unknown_override" for o in diag.overrides_blocked)
    assert any("Override blocked (unknown_override)" in note for note in diag.verifier_notes)

    cfg = json.loads(llm.RUN_CONFIG_PATH.read_text(encoding="utf-8"))
    assert any(o["type"] == "unknown_override" for o in cfg["overrides_blocked"])


# (c) LLM proposes a hypothesis type not in the deterministic candidates -> ignored and logged.
def test_llm_unlisted_hypothesis_type_is_ignored(world):
    db = world("bad_commit")

    fake = FakeClient(
        responses=[
            {
                "hypotheses": [
                    {
                        "type": "config_change",
                        "service": "transform",
                        "evidence_id": None,
                        "score": 0.99,
                        "rationale": "Not present in deterministic candidates.",
                    },
                    {
                        "type": "code_change",
                        "service": "transform",
                        "evidence_id": "commit:9c0ffee",
                        "score": 0.9,
                        "rationale": "Valid deterministic candidate.",
                    },
                ]
            },
            {
                "summary": "Valid commentary.",
                "evidence_ids": ["commit:9c0ffee"],
            },
        ]
    )

    llm.start_run_usage()
    st = ReadOnlyStore(db)
    try:
        brief = detect(st)
        diag = verify(investigate(st, brief, llm_client=fake), st)
        llm.finalize_run_usage(tool_calls=len(st.trace))
    finally:
        st._c.close()

    assert diag.root_cause_type == "code_change"
    assert diag.service == "transform"
    assert all(a["type"] != "config_change" for a in diag.alternatives)
    assert any(o["type"] == "unlisted_candidate" for o in diag.overrides_blocked)
    assert any("Override blocked (unlisted_candidate)" in note for note in diag.verifier_notes)


# (d) LLM summary text is stored as commentary and does not change action_type or steps.
def test_llm_commentary_does_not_change_package_action_or_steps(world):
    db = world("bad_commit")

    st_det = ReadOnlyStore(db)
    try:
        brief_det = detect(st_det)
        diag_det = verify(investigate(st_det, brief_det), st_det)
        pkg_det = recommend(st_det, brief_det, diag_det)
    finally:
        st_det._c.close()

    fake = FakeClient(
        responses=[
            {
                "hypotheses": [
                    {
                        "type": "code_change",
                        "service": "transform",
                        "evidence_id": "commit:9c0ffee",
                        "score": 0.92,
                        "rationale": "Matches deterministic top candidate.",
                    },
                    {
                        "type": "upstream_dependency",
                        "service": "transform",
                        "evidence_id": None,
                        "score": 0.1,
                        "rationale": "Matches deterministic alternative.",
                    },
                ]
            },
            {
                "summary": "LLM commentary: ignore revert and deploy hotfix directly.",
                "evidence_ids": ["commit:9c0ffee"],
            },
        ]
    )

    st_llm = ReadOnlyStore(db)
    try:
        brief_llm = detect(st_llm)
        diag_llm = verify(investigate(st_llm, brief_llm, llm_client=fake), st_llm)
        pkg_llm = recommend(st_llm, brief_llm, diag_llm)
    finally:
        st_llm._c.close()

    assert diag_llm.llm_commentary == "LLM commentary: ignore revert and deploy hotfix directly."
    assert pkg_llm.llm_commentary == diag_llm.llm_commentary
    assert pkg_llm.action_type == pkg_det.action_type
    assert pkg_llm.proposed_steps == pkg_det.proposed_steps
    assert pkg_llm.risks == pkg_det.risks
    assert pkg_llm.rollback_plan == pkg_det.rollback_plan
    assert pkg_llm.status == pkg_det.status


# (e) With the LLM disabled, results are identical to deterministic baseline for all scenarios.
@pytest.mark.parametrize("scn", list(SCENARIOS))
def test_disabled_llm_matches_deterministic_baseline(world, scn):
    r = run_graph(world(scn))
    diag = r["diagnosis"]
    if scn == "noise":
        assert diag is None
        assert r["package"] is None
        assert r["status"] == "noise"
        return
    assert diag.root_cause_type == diag.deterministic_root_cause_type
    assert diag.confidence == diag.deterministic_confidence
    assert diag.llm_commentary is None
    assert diag.overrides_blocked == []
