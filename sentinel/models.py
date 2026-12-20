from typing import Literal, Optional
from pydantic import BaseModel, Field


class IncidentBrief(BaseModel):
    is_incident: bool
    severity: Literal["none", "low", "medium", "high"]
    origin_service: Optional[str] = None
    affected_services: list[str] = Field(default_factory=list)
    first_anomaly_ts: Optional[int] = None
    metric_evidence: list[str] = Field(default_factory=list)
    reason: str


class Claim(BaseModel):
    text: str
    evidence_ids: list[str]


class Diagnosis(BaseModel):
    root_cause_type: Literal["code_change", "config_change", "upstream_dependency", "resource_exhaustion", "unknown"]
    service: Optional[str]
    summary: str
    causal_chain: list[Claim]
    confidence: int = Field(ge=0, le=100)
    confidence_breakdown: dict
    missing_evidence: list[str]
    alternatives: list[dict]
    verifier_notes: list[str] = Field(default_factory=list)
