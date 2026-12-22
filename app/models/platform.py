"""Typed Pydantic v2 contracts for the AntBox Intelligence ``/api/v1`` platform API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

UserRole = Literal["admin", "recruiter", "reviewer"]
ReviewDecisionValue = Literal["approve_verified", "reject_flagged", "request_clarification"]


class AuthUser(BaseModel):
    """Public user profile returned by auth endpoints (never includes password hash)."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    email: str
    display_name: str
    role: UserRole
    is_active: bool = True


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class LoginResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: AuthUser
    auth_mode: Literal["dev_local", "production"]


class ReviewDecisionRequest(BaseModel):
    """Immutable human verification decision recorded in ``human_review_decisions``."""

    model_config = ConfigDict(extra="forbid")

    decision: ReviewDecisionValue
    explanation: str = Field(min_length=5, max_length=1000)
    confirmed_cgpa: float | None = Field(default=None, ge=0.0, le=10.0)


class ReviewDecisionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: str
    candidate_id: str
    reviewer_id: str
    reviewer_email: str
    reviewer_role: UserRole
    decision: ReviewDecisionValue
    explanation: str
    confirmed_cgpa: float | None = None
    created_at: datetime


class InboxDraftEditRequest(BaseModel):
    """Edit request for a safe routine inbox draft (never auto-sends)."""

    model_config = ConfigDict(extra="forbid")

    draft_text: str = Field(min_length=5, max_length=4000)


class InboxDraftEditResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: str
    draft_text: str
    safety_checks_passed: bool
    blocked_reasons: list[str]
    edited_by: str
    edited_at: datetime
    auto_sent: bool = False


class InboxMarkReviewedResponse(BaseModel):
    """Records that a recruiter reviewed a safe draft (never sends the message)."""

    model_config = ConfigDict(extra="forbid")

    message_id: str
    reviewed: bool
    reviewed_by: str
    reviewed_at: datetime
    auto_sent: bool = False


class AISettingsUpdateRequest(BaseModel):
    """Non-secret provider routing update (API keys are NEVER accepted via API)."""

    model_config = ConfigDict(extra="forbid")

    llm_provider_mode: Literal["gemini", "groq", "auto", "mock"]
    llm_primary_provider: Literal["gemini", "groq"] = "gemini"
    llm_secondary_provider: Literal["gemini", "groq", "none"] = "groq"
    llm_offline_fallback: bool = True
    gemini_model: str = Field(default="gemini-2.5-flash", min_length=3, max_length=120)
    groq_model: str = Field(default="openai/gpt-oss-120b", min_length=3, max_length=120)
    llm_max_retries: int = Field(default=2, ge=0, le=5)


class RequirementParseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirement_text: str = Field(min_length=10, max_length=20000)
    requirement_id: str | None = Field(default=None, max_length=64)


class DashboardSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    synthetic_demo: bool
    total_candidates: int
    processed_resumes: int
    auto_ready_resumes: int = 0
    avg_profile_confidence: float = 0.0
    selected_requirement_id: str | None = None
    selected_requirement_title: str | None = None
    funnel_eligible_count: int = 0
    latest_shortlist_size: int = 0
    available_requirements: list[dict[str, Any]] = Field(default_factory=list)
    top_review_reasons: list[dict[str, Any]] = Field(default_factory=list)
    eligible_candidates_latest: int
    human_review_queue_count: int
    review_decisions_recorded: int
    shortlisted_candidates_total: int
    shortlist_runs_count: int
    inbox_messages_count: int
    pending_handoffs_count: int
    safe_drafts_count: int
    latest_evaluation: dict[str, Any] | None
    ai_provider_health: dict[str, Any]
    top_shortlisted_matches: list[dict[str, Any]] = Field(default_factory=list)
    recent_handoffs: list[dict[str, Any]] = Field(default_factory=list)
    recent_activity: list[dict[str, Any]]
