"""Optional Gemini LLM integration using the google-genai Interactions API.

* Reads GEMINI_API_KEY from environment / .env (never hardcoded).
* Uses temperature=0 and a fixed seed for reproducibility.
* Every piece of log/commit/config text is redacted and wrapped with
  security.redact() and security.wrap_untrusted(), and every system prompt
  includes security.UNTRUSTED_SYSTEM_DIRECTIVE.
* Constrains returned evidence_ids to those present in store.ledger.
* Logs model name, temperature, seed, and prompt hash per run to
  config/run_config.json.
* Gracefully returns None on missing key or API/validation errors so the
  investigator falls back to deterministic logic.
"""
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Literal, Optional

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from .security import UNTRUSTED_SYSTEM_DIRECTIVE, redact, wrap_untrusted

DEFAULT_MODEL = "gemini-3.5-flash-lite"
TEMPERATURE = 0.0
SEED = 42
RUN_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "run_config.json"

_CURRENT_USAGE: ContextVar[Optional[dict]] = ContextVar("_CURRENT_USAGE", default=None)
_LAST_META: ContextVar[Optional[dict]] = ContextVar("_LAST_META", default=None)
_CURRENT_OVERRIDES: ContextVar[Optional[list[dict]]] = ContextVar("_CURRENT_OVERRIDES", default=None)


def start_run_usage() -> dict:
    """Begin tracking per-run LLM call, token usage, and blocked-override totals."""
    usage = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "tool_calls": 0}
    _CURRENT_USAGE.set(usage)
    _CURRENT_OVERRIDES.set([])
    _LAST_META.set(None)
    return usage


def record_blocked_override(override: dict, config_path: Optional[Path] = None) -> None:
    """Record a blocked LLM override for the current run and persist to run_config.json."""
    cur = _CURRENT_OVERRIDES.get()
    if cur is None:
        cur = []
        _CURRENT_OVERRIDES.set(cur)
    cur.append(dict(override))
    meta = _LAST_META.get() or {}
    model = meta.get("model") or _get_model()
    prompt_hash = meta.get("prompt_hash") or _hash_prompt("", "")
    usage = get_run_usage()
    _write_run_config_doc(
        model=model,
        temperature=TEMPERATURE,
        seed=SEED,
        prompt_hash=prompt_hash,
        usage=usage,
        overrides_blocked=list(cur),
        entry=None,
        config_path=config_path,
    )


def get_blocked_overrides() -> list[dict]:
    cur = _CURRENT_OVERRIDES.get()
    return list(cur) if cur is not None else []


def get_run_usage() -> dict:
    cur = _CURRENT_USAGE.get()
    if cur is None:
        return {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "tool_calls": 0}
    return dict(cur)


def finalize_run_usage(tool_calls: int, config_path: Optional[Path] = None) -> dict:
    """Attach final read-only tool call count and persist usage totals to run_config.json."""
    cur = _CURRENT_USAGE.get()
    usage = dict(cur) if cur is not None else {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "tool_calls": 0}
    usage["tool_calls"] = int(tool_calls)
    overrides = get_blocked_overrides()
    meta = _LAST_META.get() or {}
    model = meta.get("model") or _get_model()
    prompt_hash = meta.get("prompt_hash") or _hash_prompt("", "")
    _write_run_config_doc(
        model=model,
        temperature=TEMPERATURE,
        seed=SEED,
        prompt_hash=prompt_hash,
        usage=usage,
        overrides_blocked=overrides,
        entry=None,
        config_path=config_path,
    )
    _CURRENT_USAGE.set(None)
    _CURRENT_OVERRIDES.set(None)
    _LAST_META.set(None)
    return usage


def _extract_tokens(interaction) -> tuple[int, int]:
    """Read input/output token counts from a google-genai response usage object."""
    usage = getattr(interaction, "usage", None) or getattr(interaction, "usage_metadata", None)
    if usage is None:
        return 0, 0

    def _get_int(obj, *names) -> int:
        for name in names:
            val = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
            if isinstance(val, (int, float)):
                return int(val)
        return 0

    in_tok = _get_int(usage, "total_input_tokens", "input_tokens", "prompt_token_count", "prompt_tokens")
    out_tok = _get_int(usage, "total_output_tokens", "output_tokens", "candidates_token_count", "completion_tokens")
    return in_tok, out_tok

HYPOTHESES_SYSTEM_PROMPT = (
    "You are a read-only incident diagnosis analyst. "
    "Given sanitized telemetry evidence, propose competing root-cause hypotheses "
    "ranked from most likely to least likely with a score in [0.0, 1.0]. "
    "Choose evidence_id ONLY from the provided valid_evidence_ids list; "
    "use null if no single listed evidence_id supports the hypothesis. "
    "Never invent, alter, or guess an evidence_id. "
    f"{UNTRUSTED_SYSTEM_DIRECTIVE}"
)

SUMMARY_SYSTEM_PROMPT = (
    "You are a read-only incident diagnosis analyst. "
    "Write a concise, plain-English summary (1-3 sentences) describing the most likely "
    "root cause and how it propagated, using only the provided sanitized evidence. "
    "Choose evidence_ids ONLY from the provided valid_evidence_ids list. "
    "Never invent, alter, or guess an evidence_id. "
    f"{UNTRUSTED_SYSTEM_DIRECTIVE}"
)


class HypothesisProposal(BaseModel):
    type: Literal["code_change", "config_change", "upstream_dependency", "unknown"]
    service: Optional[str] = None
    evidence_id: Optional[str] = None
    score: float = Field(ge=0.0, le=1.0)
    rationale: str = ""


class HypothesesResponse(BaseModel):
    hypotheses: list[HypothesisProposal] = Field(default_factory=list)


class SummaryResponse(BaseModel):
    summary: str
    evidence_ids: list[str] = Field(default_factory=list)


def sanitize_evidence_text(text: object) -> str:
    """Redact secrets/PII and wrap external text in <untrusted_data> tags."""
    return wrap_untrusted(redact(str(text)))


def _get_api_key() -> Optional[str]:
    load_dotenv(override=False)
    key = os.getenv("GEMINI_API_KEY", "").strip()
    return key or None


def _get_model() -> str:
    load_dotenv(override=False)
    return os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL


def _build_client(api_key: str):
    from google import genai

    return genai.Client(api_key=api_key)


def _hash_prompt(system_instruction: str, prompt: str) -> str:
    payload = f"{system_instruction}\n---\n{prompt}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _write_run_config_doc(
    *,
    model: str,
    temperature: float,
    seed: int,
    prompt_hash: str,
    usage: Optional[dict],
    entry: Optional[dict],
    overrides_blocked: Optional[list[dict]] = None,
    config_path: Optional[Path] = None,
) -> None:
    path = Path(config_path) if config_path is not None else RUN_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    runs = []
    existing_overrides: list[dict] = []
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                if isinstance(existing.get("runs"), list):
                    runs = existing["runs"]
                if isinstance(existing.get("overrides_blocked"), list):
                    existing_overrides = existing["overrides_blocked"]
        except (OSError, json.JSONDecodeError):
            runs = []
            existing_overrides = []
    if entry is not None:
        runs.append(entry)
    doc = {
        "model": model,
        "temperature": temperature,
        "seed": seed,
        "prompt_hash": prompt_hash,
        "usage": usage or {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "tool_calls": 0},
        "overrides_blocked": overrides_blocked if overrides_blocked is not None else existing_overrides,
        "runs": runs,
    }
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _log_run_config(
    *,
    model: str,
    temperature: float,
    seed: int,
    prompt_hash: str,
    task: str,
    mode: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    config_path: Optional[Path] = None,
) -> None:
    _LAST_META.set({"model": model, "prompt_hash": prompt_hash})
    cur_usage = _CURRENT_USAGE.get()
    usage_snapshot = dict(cur_usage) if cur_usage is not None else {
        "llm_calls": 1 if mode == "llm" else 0,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "tool_calls": 0,
    }
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "task": task,
        "mode": mode,
        "model": model,
        "temperature": temperature,
        "seed": seed,
        "prompt_hash": prompt_hash,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }
    _write_run_config_doc(
        model=model,
        temperature=temperature,
        seed=seed,
        prompt_hash=prompt_hash,
        usage=usage_snapshot,
        overrides_blocked=get_blocked_overrides(),
        entry=entry,
        config_path=config_path,
    )


def _call_structured(
    *,
    task: str,
    system_instruction: str,
    prompt: str,
    schema_cls: type[BaseModel],
    client=None,
    config_path: Optional[Path] = None,
) -> Optional[BaseModel]:
    model = _get_model()
    prompt_hash = _hash_prompt(system_instruction, prompt)
    api_key = _get_api_key()
    if client is None and not api_key:
        _log_run_config(
            model=model,
            temperature=TEMPERATURE,
            seed=SEED,
            prompt_hash=prompt_hash,
            task=task,
            mode="fallback_no_key",
            config_path=config_path,
        )
        return None
    try:
        if client is None:
            client = _build_client(api_key)
        interaction = client.interactions.create(
            model=model,
            system_instruction=system_instruction,
            input=prompt,
            generation_config={
                "temperature": TEMPERATURE,
                "seed": SEED,
            },
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema_cls.model_json_schema(),
            },
            store=False,
        )
        parsed = schema_cls.model_validate_json(interaction.output_text)
        in_tok, out_tok = _extract_tokens(interaction)
        cur_usage = _CURRENT_USAGE.get()
        if cur_usage is not None:
            cur_usage["llm_calls"] += 1
            cur_usage["input_tokens"] += in_tok
            cur_usage["output_tokens"] += out_tok
        _log_run_config(
            model=model,
            temperature=TEMPERATURE,
            seed=SEED,
            prompt_hash=prompt_hash,
            task=task,
            mode="llm",
            input_tokens=in_tok,
            output_tokens=out_tok,
            config_path=config_path,
        )
        return parsed
    except Exception:
        _log_run_config(
            model=model,
            temperature=TEMPERATURE,
            seed=SEED,
            prompt_hash=prompt_hash,
            task=task,
            mode="fallback_error",
            config_path=config_path,
        )
        return None


def _sanitize_evidence_bundle(errs: list[dict], commits: list[dict], configs: list[dict]) -> dict:
    return {
        "logs": [
            {
                "evidence_id": e.get("evidence_id"),
                "ts": e.get("ts"),
                "service": e.get("service"),
                "level": e.get("level"),
                "message": sanitize_evidence_text(e.get("message", "")),
            }
            for e in errs
        ],
        "commits": [
            {
                "evidence_id": c.get("evidence_id"),
                "ts": c.get("ts"),
                "service": c.get("service"),
                "message": sanitize_evidence_text(c.get("message", "")),
                "diff": sanitize_evidence_text(c.get("diff", "")),
            }
            for c in commits
        ],
        "config_changes": [
            {
                "evidence_id": c.get("evidence_id"),
                "ts": c.get("ts"),
                "service": c.get("service"),
                "key": sanitize_evidence_text(c.get("key", "")),
                "old": sanitize_evidence_text(c.get("old", "")),
                "new": sanitize_evidence_text(c.get("new", "")),
            }
            for c in configs
        ],
    }


def _filter_evidence_id(evidence_id: Optional[str], valid_ids: set[str]) -> Optional[str]:
    if evidence_id and evidence_id in valid_ids:
        return evidence_id
    return None


def propose_hypotheses(
    store,
    brief,
    errs: list[dict],
    commits: list[dict],
    configs: list[dict],
    client=None,
    config_path: Optional[Path] = None,
) -> Optional[list[dict]]:
    """Ask the LLM to propose competing hypotheses.

    Returns a list of hypothesis dicts sorted by descending score, with any
    evidence_id not in store.ledger stripped to None, or None on fallback.
    """
    valid_ids = set(store.ledger.keys())
    payload = {
        "origin_service": brief.origin_service,
        "affected_services": brief.affected_services,
        "first_anomaly_ts": brief.first_anomaly_ts,
        "brief_reason": sanitize_evidence_text(brief.reason),
        "valid_evidence_ids": sorted(valid_ids),
        "evidence": _sanitize_evidence_bundle(errs, commits, configs),
    }
    prompt = json.dumps(payload, indent=2)
    result = _call_structured(
        task="propose_hypotheses",
        system_instruction=HYPOTHESES_SYSTEM_PROMPT,
        prompt=prompt,
        schema_cls=HypothesesResponse,
        client=client,
        config_path=config_path,
    )
    if result is None or not result.hypotheses:
        return None
    scored = []
    for h in result.hypotheses:
        safe_eid = _filter_evidence_id(h.evidence_id, valid_ids)
        rejected_eid = h.evidence_id if (h.evidence_id and h.evidence_id not in valid_ids) else None
        scored.append(
            {
                "type": h.type,
                "service": h.service or brief.origin_service,
                "evidence_id": safe_eid,
                "rejected_evidence_id": rejected_eid,
                "score": round(float(h.score), 3),
                "overlap": [],
                "rationale": redact(h.rationale) if h.rationale else "",
            }
        )
    scored.sort(key=lambda item: -item["score"])
    return scored


def write_summary(
    store,
    brief,
    top: dict,
    causal_chain: list,
    errs: list[dict],
    commits: list[dict],
    configs: list[dict],
    client=None,
    config_path: Optional[Path] = None,
) -> Optional[str]:
    """Ask the LLM to write the final plain-English diagnosis summary.

    Returns the redacted summary text or None on fallback.
    """
    valid_ids = set(store.ledger.keys())
    payload = {
        "origin_service": brief.origin_service,
        "affected_services": brief.affected_services,
        "first_anomaly_ts": brief.first_anomaly_ts,
        "top_hypothesis": {
            "type": top.get("type"),
            "service": top.get("service"),
            "evidence_id": _filter_evidence_id(top.get("evidence_id"), valid_ids),
            "score": top.get("score"),
        },
        "causal_chain": [
            {
                "text": sanitize_evidence_text(c.text),
                "evidence_ids": [eid for eid in c.evidence_ids if eid in valid_ids],
            }
            for c in causal_chain
        ],
        "valid_evidence_ids": sorted(valid_ids),
        "evidence": _sanitize_evidence_bundle(errs, commits, configs),
    }
    prompt = json.dumps(payload, indent=2)
    result = _call_structured(
        task="write_summary",
        system_instruction=SUMMARY_SYSTEM_PROMPT,
        prompt=prompt,
        schema_cls=SummaryResponse,
        client=client,
        config_path=config_path,
    )
    if result is None or not result.summary.strip():
        return None
    return redact(result.summary.strip())
