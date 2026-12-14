"""Strict Pydantic v2 input and output schemas for the sub-watchdog agent."""

from typing import Literal

from pydantic import BaseModel, Field


SubscriptionCategory = Literal[
    "streaming",
    "cloud_storage",
    "productivity",
    "fitness",
    "music",
    "news",
    "ai_tools",
    "other",
]

SubscriptionActionType = Literal["cancel", "downgrade"]


class LoadSubscriptionsRequest(BaseModel):
    """Input schema for loading active or all synthetic subscriptions."""

    include_cancelled: bool = Field(
        description="Set true to include cancelled subscriptions; false for active only.",
    )


class UnusedDuplicateAuditRequest(BaseModel):
    """Input schema for auditing unused and overlapping category subscriptions."""

    unused_days_threshold: int = Field(
        ge=7,
        le=365,
        description=(
            "Number of inactive days above which a subscription is flagged as unused "
            "(recommended: 30)."
        ),
    )


class PriceHikeTrialAuditRequest(BaseModel):
    """Input schema for detecting price increases and expiring free trials."""

    trial_renewal_window_days: int = Field(
        ge=1,
        le=60,
        description=(
            "Lookahead window in days for flagging free trials about to convert to paid "
            "(recommended: 7)."
        ),
    )


class SavingsPlanRequest(BaseModel):
    """Input schema for computing ranked monthly and annual savings."""

    target_monthly_budget: float = Field(
        gt=0.0,
        description="User's desired maximum monthly subscription spend in USD.",
    )
    essential_keep_list: list[str] = Field(
        description=(
            "Subscription names or IDs the user marked as essential and must NOT be "
            "recommended for cancellation (pass [] if none)."
        ),
    )


class CancelOrDowngradeRequest(BaseModel):
    """Input schema for a HITL-gated synthetic cancellation or tier downgrade."""

    subscription_id: str = Field(
        pattern=r"^SUB-\d{3,}$",
        description="Unique synthetic subscription identifier (e.g., 'SUB-102').",
    )
    action: SubscriptionActionType = Field(
        description="Action to execute: 'cancel' or 'downgrade'.",
    )
    target_tier: str = Field(
        min_length=1,
        max_length=60,
        description=(
            "New tier name when downgrading (e.g., 'Standard Basic'), or 'none' when cancelling."
        ),
    )
    recipient_contact: str = Field(
        min_length=3,
        max_length=120,
        description="Synthetic user email or phone for confirmation notice (scrubbed in logs).",
    )
    reason: str = Field(
        min_length=3,
        max_length=200,
        description="Short reason for cancelling or downgrading the subscription.",
    )


class ToolErrorResponse(BaseModel):
    """Structured error payload providing LLM recovery instructions."""

    status: Literal["error"] = "error"
    error_code: str
    message: str
    recovery_instruction: str


class SpendAuditCriticEvaluation(BaseModel):
    """Structured self-evaluation verdict for spend_audit_quality_critic."""

    grade: Literal["pass", "fail"] = Field(
        description="Pass if savings math, keep-list rules, and privacy checks all hold.",
    )
    savings_math_verified: bool = Field(
        description="True if monthly and annualized (12x) savings match audited subscriptions.",
    )
    keep_list_respected: bool = Field(
        description="True if zero essential keep-list items were recommended for cancellation.",
    )
    pii_free: bool = Field(
        description="True if zero raw emails, phone numbers, or card numbers appear in the plan.",
    )
    issues: list[str] = Field(
        description="List of specific issues found, or empty list when grade is 'pass'.",
    )
    summary: str = Field(
        description="Concise audit justification.",
    )
