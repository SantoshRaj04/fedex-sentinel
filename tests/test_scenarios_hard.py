import pytest

from sentinel.pipeline import run_graph
from sentinel.simulator import build


@pytest.fixture
def world(tmp_path):
    return lambda s: build(s, str(tmp_path / f"{s}.db"))


@pytest.mark.parametrize(
    "scn,expected_type,expected_service",
    [
        ("schema_drift", "config_change", "ingestion"),
        ("oom_crash_loop", "resource_exhaustion", "transform"),
        ("two_changes", "config_change", "warehouse"),
        ("red_herring", "config_change", "warehouse"),
    ],
)
def test_hard_scenarios(world, scn, expected_type, expected_service):
    r = run_graph(world(scn))
    brief = r["brief"]
    diag = r["diagnosis"]
    assert brief.is_incident, f"Expected incident for {scn}, got: {brief}"
    assert diag is not None, f"Expected diagnosis for {scn}"
    assert diag.root_cause_type == expected_type, (
        f"Expected root_cause_type={expected_type!r}, got {diag.root_cause_type!r} "
        f"(service={diag.service!r}, alternatives={diag.alternatives})"
    )
    assert diag.service == expected_service, (
        f"Expected service={expected_service!r}, got {diag.service!r} "
        f"(root_cause_type={diag.root_cause_type!r}, alternatives={diag.alternatives})"
    )
