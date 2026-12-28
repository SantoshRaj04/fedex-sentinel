"""Append-only human decision audit log.

Approving only records the reviewer's decision in audit/decisions.jsonl.
This module never touches any platform database or calls any platform tool.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Optional

from .security import redact

ALLOWED_DECISIONS = ("approve", "reject", "send_back")
DEFAULT_AUDIT_PATH = Path(__file__).resolve().parent.parent / "audit" / "decisions.jsonl"


def record_decision(
    package_id: str,
    decision: str,
    reviewer: str,
    note: str = "",
    audit_path: Optional[Path] = None,
) -> dict:
    """Validate and append a human approval decision to the JSONL audit log."""
    if decision not in ALLOWED_DECISIONS:
        raise ValueError(
            f"Invalid decision {decision!r}; must be one of {', '.join(ALLOWED_DECISIONS)}."
        )
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "package_id": redact(str(package_id)),
        "decision": decision,
        "reviewer": redact(str(reviewer)),
        "note": redact(str(note)),
    }
    path = Path(audit_path) if audit_path is not None else DEFAULT_AUDIT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    return entry
