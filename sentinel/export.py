"""Export approval packages as matching redacted JSON and Markdown files."""
import json
from pathlib import Path
from typing import Optional

from .models import ApprovalPackage
from .security import redact

DEFAULT_PACKAGES_DIR = Path(__file__).resolve().parent.parent / "packages"


def _redact_value(val):
    if isinstance(val, str):
        return redact(val)
    if isinstance(val, list):
        return [_redact_value(v) for v in val]
    if isinstance(val, dict):
        return {k: _redact_value(v) for k, v in val.items()}
    return val


def to_redacted_dict(package: ApprovalPackage | dict) -> dict:
    raw = package.model_dump() if hasattr(package, "model_dump") else dict(package)
    return _redact_value(raw)


def render_markdown(pkg: dict) -> str:
    """Render an approval package dictionary as human-readable Markdown."""
    vp = pkg.get("validation_plan", {})
    lines = [
        f"# Approval Package: {pkg['title']}",
        "",
        f"- **Package ID:** `{pkg['package_id']}`",
        f"- **Status:** `{pkg['status']}`",
        f"- **Failure Domain:** `{pkg['failure_domain']}`",
        f"- **Root Cause Type:** `{pkg['root_cause_type']}`",
        f"- **Action Type:** `{pkg['action_type']}`",
        f"- **Target Service:** `{pkg.get('target_service')}`",
        f"- **Confidence:** {pkg['confidence']}%",
        f"- **Allowed Decisions:** {', '.join(f'`{d}`' for d in pkg.get('allowed_decisions', []))}",
        "",
        "## Incident Summary",
        "",
        pkg["incident_summary"],
        "",
        "## Proposed Steps",
        "",
    ]
    for i, step in enumerate(pkg.get("proposed_steps", []), start=1):
        lines.append(f"{i}. {step}")

    lines += ["", "## Evidence IDs", ""]
    if pkg.get("evidence_ids"):
        for eid in pkg["evidence_ids"]:
            lines.append(f"- `{eid}`")
    else:
        lines.append("- None")

    lines += ["", "## Risks", ""]
    for risk in pkg.get("risks", []):
        lines.append(f"- {risk}")

    lines += [
        "",
        "## Expected Impact",
        "",
        pkg.get("expected_impact", ""),
        "",
        "## Validation Plan",
        "",
        f"- **Observation Window:** {vp.get('observation_minutes', 0)} minutes",
        f"- **Metrics to Watch:** {', '.join(f'`{m}`' for m in vp.get('metrics_to_watch', []))}",
        "- **Baseline Values (pre-onset median):**",
    ]
    for metric, val in vp.get("baseline_values", {}).items():
        lines.append(f"  - `{metric}`: `{val}`")
    lines.append("- **Success Criteria:**")
    for crit in vp.get("success_criteria", []):
        lines.append(f"  - {crit}")

    lines += ["", "## Rollback Plan", ""]
    for step in pkg.get("rollback_plan", []):
        lines.append(f"- {step}")

    lines += ["", "## What We Do Not Know", ""]
    unknowns = pkg.get("what_we_do_not_know", [])
    if unknowns:
        for item in unknowns:
            lines.append(f"- {item}")
    else:
        lines.append("- No explicit evidence gaps recorded.")
    if pkg.get("llm_commentary"):
        lines += ["", "## LLM Commentary", "", pkg["llm_commentary"]]
    lines.append("")
    return "\n".join(lines)


def export_package(
    package: ApprovalPackage | dict,
    label: str,
    out_dir: Optional[Path] = None,
) -> tuple[Path, Path]:
    """Write `<label>.json` and `<label>.md` with identical redacted package content."""
    target_dir = Path(out_dir) if out_dir is not None else DEFAULT_PACKAGES_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    data = to_redacted_dict(package)
    json_path = target_dir / f"{label}.json"
    md_path = target_dir / f"{label}.md"
    json_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(data), encoding="utf-8")
    return json_path, md_path
