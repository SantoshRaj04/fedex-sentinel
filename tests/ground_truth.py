"""Ground-truth labels for benchmark scenarios.

Kept strictly outside sentinel/ so diagnosis code can never import or branch on labels.
"""

GROUND_TRUTH: dict[str, dict] = {
    "bad_commit": {
        "is_incident": True,
        "root_cause_type": "code_change",
        "service": "transform",
    },
    "bad_config": {
        "is_incident": True,
        "root_cause_type": "config_change",
        "service": "warehouse",
    },
    "upstream_timeout": {
        "is_incident": True,
        "root_cause_type": "upstream_dependency",
        "service": "ingestion",
    },
    "noise": {
        "is_incident": False,
        "root_cause_type": None,
        "service": None,
    },
    "schema_drift": {
        "is_incident": True,
        "root_cause_type": "config_change",
        "service": "ingestion",
    },
    "oom_crash_loop": {
        "is_incident": True,
        "root_cause_type": "resource_exhaustion",
        "service": "transform",
    },
    "two_changes": {
        "is_incident": True,
        "root_cause_type": "config_change",
        "service": "warehouse",
    },
    "red_herring": {
        "is_incident": True,
        "root_cause_type": "config_change",
        "service": "warehouse",
    },
    "disk_full": {
        "is_incident": True,
        "root_cause_type": "resource_exhaustion",
        "service": "warehouse",
    },
    "traffic_spike": {
        "is_incident": True,
        "root_cause_type": "resource_exhaustion",
        "service": "ingestion",
    },
    "bad_commit_in_ancestor": {
        "is_incident": True,
        "root_cause_type": "code_change",
        "service": "queue",
    },
}
