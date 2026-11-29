"""Shared data contracts (v1.0).

Every message that crosses a module boundary is one of these models and is
validated on the way in and out. The design rationale is in 01-共享契约.md.
Rules worth remembering:
  * Evidence is append-only and always carries its source.
  * "Not mentioned" is evidence too: status="unknown", display="原帖没提".
  * Text shown to the user exists in both reply languages: `display` (Chinese) and `display_en`
    (English); ScorePart has `why` / `why_en`, PreferenceDelta `note` / `note_en`. The English
    fields are optional (None = fall back to the Chinese text) and never appear in Chinese payloads.
  * Ground-truth labels never live in these runtime models (they are in gold/).
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, timezone
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

CONTRACT_VERSION = "1.0"


# ---------------------------------------------------------------- helpers
def new_id(prefix: str) -> str:
    """Short random id such as 'req_1a2b3c4d'."""
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def now() -> datetime:
    return datetime.now(timezone.utc)


def evidence_id(listing_id: str | None, field: str, producer: str, index: int | None = None) -> str:
    """Deterministic id, so the same fact from the same producer always dedups.

    e.g. 'pg:24000001#pet_policy@listing', 'global#lease_rule.R04@listing'
    """
    base = listing_id or "global"
    suffix = f".{index}" if index is not None else ""
    return f"{base}#{field}{suffix}@{producer}"


# ---------------------------------------------------------------- basics
class LatLng(BaseModel):
    lat: float
    lng: float


class Place(BaseModel):
    name: str
    latlng: LatLng
    source: Literal["onemap", "user", "memory", "default"] = "onemap"
    postal: str | None = None


class DateWindow(BaseModel):
    earliest: date
    latest: date


Prov = Literal["user", "memory", "default", "inferred"]


# ---------------------------------------------------------------- listing
class Listing(BaseModel):
    listing_id: str                                   # "{source}:{native id}"
    source: Literal["srx", "propertyguru", "edgeprop", "xiaohongshu", "carousell", "synthetic"]
    url: str | None = None
    title: str
    building: str | None = None
    property_type: Literal["hdb", "condo", "apartment", "landed", "other"] | None = None
    rent_sgd: int | None = None
    size_sqft: int | None = None
    bedrooms: int | None = None
    bathrooms: int | None = None
    built_year: int | None = None
    available_text: str | None = None
    available_from: date | None = None
    listed_on: date | None = None
    furnishing_text: str | None = None
    lease_text: str | None = None
    floor_text: str | None = None
    latlng: LatLng | None = None                      # None only while waiting for geocoding
    geo_precision: Literal["exact", "building", "postal", "approx", "missing"] = "exact"
    address: str | None = None
    postal: str | None = None
    district: int | None = None
    description: str | None = None                    # redacted
    features: list[str] = Field(default_factory=list) # structured tags from the source site, e.g. "pet_friendly"
    snapshot_date: date


# ---------------------------------------------------------------- requirement
class Pet(BaseModel):
    species: Literal["dog", "cat", "other"]
    breed: str | None = None
    weight_kg: float | None = None


class AreaRule(BaseModel):
    name: str
    bbox: tuple[float, float, float, float] | None = None   # lat_min, lat_max, lng_min, lng_max
    planning_area: str | None = None                         # a URA planning area: its boundary is the area
    mode: Literal["exclude", "penalize", "only"] = "exclude" # only = the home must be inside


AmenityType = Literal["mrt", "hawker", "supermarket", "park", "dog_run"]


class AmenityNeed(BaseModel):
    need_id: str
    raw_text: str
    amenity_type: AmenityType | None = None
    max_walk_min: int | None = None
    strength: Literal["must", "nice"] = "nice"
    supported: bool | None = None


class UserRequirement(BaseModel):
    # required (clarify if any is missing)
    anchor: Place | None = None
    budget_max: int | None = None
    unit_kind: Literal["whole_unit", "room"] | None = None
    move_in: DateWindow | None = None
    # optional
    budget_target: int | None = None
    bedrooms_min: int | None = None
    bathrooms_min: int | None = None
    lease_months: int | None = None
    pets: list[Pet] = Field(default_factory=list)
    max_commute_min: int | None = None
    max_walk_mrt_min: int | None = None
    property_types: list[Literal["hdb", "condo", "apartment", "landed"]] = Field(default_factory=list)
    min_built_year: int | None = None
    exclude_dual_key: bool = False
    budget_unlimited: bool = False                          # the user said there is no budget cap
    areas: list[AreaRule] = Field(default_factory=list)
    needs: list[AmenityNeed] = Field(default_factory=list)
    # meta
    hard: list[str] = Field(default_factory=list)           # red-line fields, never relaxed automatically
    provenance: dict[str, Prov] = Field(default_factory=dict)
    weights: dict[str, float] = Field(default_factory=dict)

    REQUIRED: ClassVar[tuple[str, ...]] = ("anchor", "budget_max", "unit_kind", "move_in")

    def missing_required(self) -> list[str]:
        return [f for f in self.REQUIRED if getattr(self, f) is None
                and not (f == "budget_max" and self.budget_unlimited)]


# ---------------------------------------------------------------- evidence
class Source(BaseModel):
    kind: Literal["listing_field", "listing_text", "api", "dataset", "computed", "rule", "corpus", "user"]
    ref: str
    method: Literal["field", "regex", "llm", "api", "formula", "human"]
    quote: str | None = None
    span: tuple[int, int] | None = None


class Evidence(BaseModel):
    evidence_id: str
    listing_id: str | None
    field: str
    value: Any = None
    display: str
    display_en: str | None = None                     # English rendering of `display`
    unit: str | None = None
    status: Literal["confirmed", "inferred", "unknown", "conflict"]
    confidence: float = 1.0
    source: Source
    producer: str
    created_at: datetime = Field(default_factory=now)


# Controlled vocabulary for Evidence.field (prefix match for the dotted ones).
EVIDENCE_FIELDS = {
    "rent", "size_sqft", "built_year", "property_type", "bedrooms", "bathrooms",
    "unit_kind", "dual_key", "pet_policy", "availability", "listed_on", "furnishing",
    "lease_terms", "risk.discrimination", "risk.fraud", "risk.injection", "missing_info",
    "open_question", "quality_score", "lease_rule", "commute_min", "route", "walk_mrt_min",
    "nearest_mrt", "area_flag", "amenity", "need_satisfied", "score",
}

# Question ids the listing agent emits and outreach renders.
QUESTION_IDS = ("Q_PET", "Q_BYLAWS", "Q_START", "Q_FURNISH", "Q_WHOLE", "Q_DK", "Q_RENT", "Q_LEASE")


def field_is_known(field: str) -> bool:
    return field in EVIDENCE_FIELDS or field.split(".")[0] in EVIDENCE_FIELDS or \
        ".".join(field.split(".")[:2]) in EVIDENCE_FIELDS


# ---------------------------------------------------------------- agent envelope
class Usage(BaseModel):
    tokens_in: int = 0
    tokens_out: int = 0
    llm_calls: int = 0
    api_calls: int = 0
    cache_hits: int = 0
    latency_ms: int = 0


class AgentError(BaseModel):
    code: Literal["TIMEOUT", "UPSTREAM", "SCHEMA", "GUARDRAIL_BLOCK", "BUDGET", "NOT_FOUND", "INTERNAL"]
    message: str
    listing_id: str | None = None
    retryable: bool = False


class AgentRequest(BaseModel):
    request_id: str = Field(default_factory=lambda: new_id("req"))
    trace_id: str
    session_id: str
    agent: Literal["listing_agent", "geo_agent", "outreach"]
    task: str
    payload: dict = Field(default_factory=dict)
    deadline_ms: int = 30000
    max_tokens: int | None = None


class AgentResponse(BaseModel):
    request_id: str
    trace_id: str
    agent: str
    task: str
    status: Literal["ok", "partial", "error"]
    evidence: list[Evidence] = Field(default_factory=list)
    result: dict = Field(default_factory=dict)
    errors: list[AgentError] = Field(default_factory=list)
    degraded: bool = False
    usage: Usage = Field(default_factory=Usage)


# ---------------------------------------------------------------- orchestrator output
class ScorePart(BaseModel):
    dim: str
    weight: float
    score: int
    why: str
    why_en: str | None = None                         # English rendering of `why`
    evidence_ids: list[str] = Field(default_factory=list)


class ScoreBreakdown(BaseModel):
    listing_id: str
    total: int
    parts: list[ScorePart]
    weights_version: str = "default"


class ReasonItem(BaseModel):
    template: str
    text: str
    evidence_ids: list[str]


class Recommendation(BaseModel):
    listing_id: str
    rank: int
    score: ScoreBreakdown
    reasons: list[ReasonItem] = Field(default_factory=list)
    caveats: list[ReasonItem] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    grounding: Literal["llm_validated", "fallback_template"] = "fallback_template"


# ---------------------------------------------------------------- approvals
class ApprovalItem(BaseModel):
    item_id: str
    display: dict = Field(default_factory=dict)
    payload_sha256: str | None = None


class ApprovalRequest(BaseModel):
    approval_id: str = Field(default_factory=lambda: new_id("apr"))
    session_id: str
    trace_id: str
    kind: Literal["shortlist", "send_message"]
    items: list[ApprovalItem]
    created_at: datetime = Field(default_factory=now)
    expires_at: datetime


ReasonCode = Literal["too_expensive", "too_far", "too_old", "too_small", "bad_area",
                     "bad_layout", "pet_risk", "other"]

REASON_TO_DIM = {"too_expensive": "rent", "too_far": "commute", "too_old": "built",
                 "too_small": "size", "bad_area": "area", "pet_risk": "pet"}


class ApprovalEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: new_id("evt"))
    approval_id: str
    item_id: str
    decision: Literal["keep", "exclude", "skip", "approve", "reject", "edit"]
    reason_code: ReasonCode | None = None
    reason_text: str | None = None
    edited_body: str | None = None
    channel: Literal["ui", "chat"] = "ui"
    decided_at: datetime = Field(default_factory=now)
    token: str | None = None


# ---------------------------------------------------------------- outreach
class PersonaFact(BaseModel):
    fact_id: str
    text_en: str
    shareable: bool


class Recipient(BaseModel):
    display_name: str
    channel: Literal["whatsapp", "email", "sms"] = "whatsapp"
    address: str


class MessageDraft(BaseModel):
    draft_id: str = Field(default_factory=lambda: new_id("drf"))
    listing_id: str
    recipient: Recipient
    body: str
    attachments: list[str] = Field(default_factory=list)
    facts_used: list[str] = Field(default_factory=list)
    questions_used: list[str] = Field(default_factory=list)
    template_id: str = "viewing_request_v1"
    payload_sha256: str = ""


def payload_sha256(recipient: Recipient | dict, body: str, attachments: list[str]) -> str:
    """Hash of exactly what the user approves; any change means a new approval."""
    rec = recipient.model_dump() if isinstance(recipient, BaseModel) else recipient
    canon = json.dumps({"recipient": rec, "body": body.strip(), "attachments": sorted(attachments)},
                       ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


# ---------------------------------------------------------------- learn
class FeedbackEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: new_id("fb"))
    session_id: str
    listing_id: str | None = None
    kind: Literal["keep", "exclude", "statement", "correction"]
    reason_code: ReasonCode | None = None
    text: str | None = None
    correction: dict | None = None
    score_snapshot: ScoreBreakdown | None = None
    created_at: datetime = Field(default_factory=now)


class PreferenceDelta(BaseModel):
    kind: Literal["weight", "drop_dim", "hard_add", "hard_remove", "default", "threshold"]
    target: str
    value: Any = None
    from_events: list[str] = Field(default_factory=list)
    needs_confirmation: bool = False
    note: str = ""
    note_en: str | None = None                        # English rendering of `note`


class ProfileChange(BaseModel):
    version: int
    deltas: list[PreferenceDelta]
    at: datetime = Field(default_factory=now)
    undone: bool = False


class PreferenceProfile(BaseModel):
    user_id: str = "demo"
    version: int = 0
    weights: dict[str, float] = Field(default_factory=dict)
    hard: dict[str, Any] = Field(default_factory=dict)
    defaults: dict[str, Any] = Field(default_factory=dict)
    dropped_dims: list[str] = Field(default_factory=list)
    keep_threshold: float | None = None
    history: list[ProfileChange] = Field(default_factory=list)


class ExampleRef(BaseModel):
    example_id: str
    field: str
    snippet: str
    label: Any
    rationale: str


# ---------------------------------------------------------------- guardrails / trace
class GuardrailDecision(BaseModel):
    checkpoint: Literal["input", "data", "tool", "output", "memory"]
    check: str
    action: Literal["allow", "flag", "redact", "block", "require_approval"]
    rule_id: str | None = None
    score: float | None = None
    detail: str | None = None
    mode: Literal["shadow", "enforce"] = "enforce"


class TraceEvent(BaseModel):
    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    session_id: str
    actor: str
    kind: Literal["user_msg", "guardrail", "intent", "plan", "llm_call", "tool_call", "agent_call",
                  "approval_request", "approval_event", "learn_update", "response", "error", "step"]
    name: str
    ts_start: datetime
    ts_end: datetime
    status: Literal["ok", "blocked", "error", "degraded"] = "ok"
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    input_digest: str | None = None
    output_digest: str | None = None
    guardrail: GuardrailDecision | None = None
    attrs: dict = Field(default_factory=dict)
