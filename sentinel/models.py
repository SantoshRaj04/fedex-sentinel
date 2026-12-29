from typing import Literal, Optional
from pydantic import BaseModel, Field

FailureDomain = Literal[
    "data_pipeline",
    "schema_change",
    "sql_transform",
    "cloud_service",
    "auth_permissions",
    "connectivity",
    "infra_config",
    "api_rate_limit_dependency",
    "data_quality",
    "code_defect",
    "other",
]

RootCauseType = Literal[
    "code_change",
    "config_change",
    "upstream_dependency",
    "resource_exhaustion",
    "unknown",
]

DecisionType = Literal["approve", "reject", "send_back"]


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


class TimelineEvent(BaseModel):
    ts: int
    event: str
    evidence_id: Optional[str] = None


class Diagnosis(BaseModel):
    root_cause_type: RootCauseType
    service: Optional[str]
    summary: str
    causal_chain: list[Claim]
    confidence: int = Field(ge=0, le=100)
    confidence_breakdown: dict
    missing_evidence: list[str]
    alternatives: list[dict]
    verifier_notes: list[str] = Field(default_factory=list)
    failure_domain: FailureDomain = "other"
    failure_domain_evidence_ids: list[str] = Field(default_factory=list)
    timeline: list[TimelineEvent] = Field(default_factory=list)
    deterministic_root_cause_type: Optional[RootCauseType] = None
    deterministic_confidence: Optional[int] = Field(default=None, ge=0, le=100)
    llm_commentary: Optional[str] = None
    overrides_blocked: list[dict] = Field(default_factory=list)


class ValidationPlan(BaseModel):
    metrics_to_watch: list[str]
    baseline_values: dict[str, float]
    success_criteria: list[str]
    observation_minutes: int


class ApprovalPackage(BaseModel):
    package_id: str
    incident_summary: str
    failure_domain: FailureDomain
    root_cause_type: RootCauseType
    action_type: str
    title: str
    target_service: Optional[str]
    proposed_steps: list[str]
    evidence_ids: list[str]
    risks: list[str]
    expected_impact: str
    validation_plan: ValidationPlan
    rollback_plan: list[str]
    confidence: int = Field(ge=0, le=100)
    status: Literal["awaiting_human_approval", "investigation_only"]
    what_we_do_not_know: list[str]
    llm_commentary: Optional[str] = None
    allowed_decisions: list[DecisionType] = Field(
        default_factory=lambda: ["approve", "reject", "send_back"]
    )
