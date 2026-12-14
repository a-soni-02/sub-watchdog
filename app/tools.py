"""Descriptive ADK tools for auditing synthetic subscriptions and cutting wasteful spend."""

from collections import defaultdict
import os
from typing import Any

from google.adk.tools import FunctionTool, ToolContext
from pydantic import ValidationError

from app.db import get_connection, utc_now_iso
from app.schemas import (
    CancelOrDowngradeRequest,
    LoadSubscriptionsRequest,
    PriceHikeTrialAuditRequest,
    SavingsPlanRequest,
    ToolErrorResponse,
    UnusedDuplicateAuditRequest,
)
from app.security import get_secret, scrub_pii


def _error_dict(error_code: str, message: str, recovery_instruction: str) -> dict[str, Any]:
    """Return a structured error dict guiding the LLM on how to recover."""
    return ToolErrorResponse(
        error_code=error_code,
        message=message,
        recovery_instruction=recovery_instruction,
    ).model_dump()


def _get_user_id(tool_context: ToolContext) -> str:
    """Resolve active synthetic user ID from ADK session state."""
    return str(tool_context.state.get("user:id", "synthetic_user_default"))


def load_synthetic_subscriptions(
    request: LoadSubscriptionsRequest,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Loads the user's synthetic subscription ledger and total monthly/annual spend.

    Call this tool first to inspect all recurring subscriptions and compute the
    baseline monthly and annualized spend before recommending reductions.

    Args:
        request: Validated filter specifying whether to include cancelled records.

    Returns:
        Dictionary containing subscriptions list, active count, total_monthly_usd,
        and total_annual_usd, or a guided error dictionary.
    """
    try:
        validated = LoadSubscriptionsRequest.model_validate(request)
    except ValidationError as exc:
        return _error_dict(
            error_code="INVALID_LOAD_REQUEST",
            message=f"Invalid parameters: {exc.errors()}",
            recovery_instruction="Pass include_cancelled as a boolean (true or false) and retry.",
        )

    user_id = _get_user_id(tool_context)
    with get_connection() as conn:
        if validated.include_cancelled:
            rows = conn.execute(
                "SELECT * FROM subscriptions WHERE user_id = ? ORDER BY monthly_usd DESC",
                (user_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM subscriptions WHERE user_id = ? AND status = 'active' ORDER BY monthly_usd DESC",
                (user_id,),
            ).fetchall()

    subs = [dict(r) for r in rows]
    total_monthly = round(sum(s["monthly_usd"] for s in subs if s["status"] == "active"), 2)
    tool_context.state["baseline_monthly_usd"] = total_monthly

    return {
        "status": "success",
        "subscription_count": len(subs),
        "total_monthly_usd": total_monthly,
        "total_annual_usd": round(total_monthly * 12, 2),
        "subscriptions": subs,
    }


def detect_unused_and_duplicate_subscriptions(
    request: UnusedDuplicateAuditRequest,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Flags unused subscriptions and overlapping duplicate categories.

    Identifies any active subscription unused for at least unused_days_threshold
    days, as well as categories where the user pays for multiple competing plans.

    Args:
        request: Validated threshold specifying minimum inactive days to flag waste.

    Returns:
        Dictionary detailing unused_subscriptions, duplicate_categories, and
        estimated_waste_monthly_usd, or a guided error dictionary.
    """
    try:
        validated = UnusedDuplicateAuditRequest.model_validate(request)
    except ValidationError as exc:
        return _error_dict(
            error_code="INVALID_THRESHOLD",
            message=f"Invalid unused_days_threshold: {exc.errors()}",
            recovery_instruction=(
                "Provide unused_days_threshold as an integer between 7 and 365 "
                "(recommended: 30) and retry."
            ),
        )

    user_id = _get_user_id(tool_context)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM subscriptions WHERE user_id = ? AND status = 'active'",
            (user_id,),
        ).fetchall()

    subs = [dict(r) for r in rows]
    unused = [s for s in subs if s["days_since_last_use"] >= validated.unused_days_threshold]

    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for sub in subs:
        by_category[sub["category"]].append(sub)

    duplicates = {
        cat: items for cat, items in by_category.items() if len(items) > 1
    }

    unused_monthly = round(sum(s["monthly_usd"] for s in unused), 2)

    return {
        "status": "success",
        "unused_days_threshold": validated.unused_days_threshold,
        "unused_subscriptions": unused,
        "duplicate_categories": duplicates,
        "unused_monthly_spend_usd": unused_monthly,
        "unused_annual_spend_usd": round(unused_monthly * 12, 2),
    }


def detect_price_hikes_and_trial_renewals(
    request: PriceHikeTrialAuditRequest,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Detects silent price increases and free trials expiring soon.

    Scans active subscriptions where current monthly cost exceeds the prior rate,
    and flags free trials set to auto-bill within trial_renewal_window_days.

    Args:
        request: Validated lookahead window in days for expiring free trials.

    Returns:
        Dictionary listing price_hikes, expiring_trials, and monthly_hike_delta_usd,
        or a guided error dictionary.
    """
    try:
        validated = PriceHikeTrialAuditRequest.model_validate(request)
    except ValidationError as exc:
        return _error_dict(
            error_code="INVALID_RENEWAL_WINDOW",
            message=f"Invalid trial_renewal_window_days: {exc.errors()}",
            recovery_instruction=(
                "Provide trial_renewal_window_days between 1 and 60 (recommended: 7) and retry."
            ),
        )

    user_id = _get_user_id(tool_context)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM subscriptions WHERE user_id = ? AND status = 'active'",
            (user_id,),
        ).fetchall()

    subs = [dict(r) for r in rows]
    price_hikes = []
    expiring_trials = []

    for sub in subs:
        delta = round(sub["monthly_usd"] - sub["previous_monthly_usd"], 2)
        if delta > 0:
            price_hikes.append(
                {
                    "sub_id": sub["sub_id"],
                    "name": sub["name"],
                    "previous_monthly_usd": sub["previous_monthly_usd"],
                    "current_monthly_usd": sub["monthly_usd"],
                    "monthly_increase_usd": delta,
                    "downgrade_monthly_usd": sub["downgrade_monthly_usd"],
                }
            )
        if sub["is_trial"] and sub["trial_days_remaining"] is not None:
            if sub["trial_days_remaining"] <= validated.trial_renewal_window_days:
                expiring_trials.append(
                    {
                        "sub_id": sub["sub_id"],
                        "name": sub["name"],
                        "trial_days_remaining": sub["trial_days_remaining"],
                        "post_trial_monthly_usd": sub["monthly_usd"],
                    }
                )

    return {
        "status": "success",
        "price_hikes": price_hikes,
        "expiring_trials": expiring_trials,
        "monthly_hike_delta_usd": round(sum(h["monthly_increase_usd"] for h in price_hikes), 2),
    }


def calculate_ranked_savings_opportunities(
    request: SavingsPlanRequest,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Ranks actionable cancellations and downgrades to meet a target monthly budget.

    Never recommends cancelling any subscription listed in essential_keep_list;
    instead checks if a cheaper tier downgrade is available.

    Args:
        request: Validated target monthly budget and essential keep-list names/IDs.

    Returns:
        Dictionary with ranked recommendations, potential_monthly_savings_usd,
        potential_annual_savings_usd, and projected_monthly_spend_usd.
    """
    try:
        validated = SavingsPlanRequest.model_validate(request)
    except ValidationError as exc:
        return _error_dict(
            error_code="INVALID_SAVINGS_PLAN_REQUEST",
            message=f"Savings plan validation failed: {exc.errors()}",
            recovery_instruction=(
                "Provide a positive target_monthly_budget (float) and essential_keep_list "
                "(list of strings, or [] if none), then retry."
            ),
        )

    keep_normalized = {item.strip().lower() for item in validated.essential_keep_list if item.strip()}
    user_id = _get_user_id(tool_context)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM subscriptions WHERE user_id = ? AND status = 'active'",
            (user_id,),
        ).fetchall()

    subs = [dict(r) for r in rows]
    baseline = round(sum(s["monthly_usd"] for s in subs), 2)
    recommendations: list[dict[str, Any]] = []

    for sub in subs:
        is_essential = (
            sub["sub_id"].lower() in keep_normalized
            or sub["name"].lower() in keep_normalized
        )
        if not is_essential and (sub["days_since_last_use"] >= 30 or sub["is_trial"]):
            reason = (
                f"Free trial converts in {sub['trial_days_remaining']} days."
                if sub["is_trial"]
                else f"Unused for {sub['days_since_last_use']} days."
            )
            recommendations.append(
                {
                    "sub_id": sub["sub_id"],
                    "name": sub["name"],
                    "recommended_action": "cancel",
                    "monthly_savings_usd": round(sub["monthly_usd"], 2),
                    "annual_savings_usd": round(sub["monthly_usd"] * 12, 2),
                    "reason": reason,
                }
            )
        elif sub["monthly_usd"] > sub["previous_monthly_usd"] and sub["downgrade_monthly_usd"] < sub["monthly_usd"]:
            savings = round(sub["monthly_usd"] - sub["downgrade_monthly_usd"], 2)
            recommendations.append(
                {
                    "sub_id": sub["sub_id"],
                    "name": sub["name"],
                    "recommended_action": "downgrade",
                    "monthly_savings_usd": savings,
                    "annual_savings_usd": round(savings * 12, 2),
                    "reason": (
                        f"Price hiked from ${sub['previous_monthly_usd']:.2f} to "
                        f"${sub['monthly_usd']:.2f}; downgrade saves ${savings:.2f}/mo."
                    ),
                }
            )

    recommendations.sort(key=lambda r: r["monthly_savings_usd"], reverse=True)
    potential_monthly = round(sum(r["monthly_savings_usd"] for r in recommendations), 2)
    projected_monthly = round(max(0.0, baseline - potential_monthly), 2)

    tool_context.state["user:essential_keep_list"] = sorted(keep_normalized)
    tool_context.state["latest_savings_plan"] = recommendations

    return {
        "status": "success",
        "baseline_monthly_usd": baseline,
        "target_monthly_budget_usd": validated.target_monthly_budget,
        "potential_monthly_savings_usd": potential_monthly,
        "potential_annual_savings_usd": round(potential_monthly * 12, 2),
        "projected_monthly_spend_usd": projected_monthly,
        "meets_budget_target": projected_monthly <= validated.target_monthly_budget,
        "recommendations": recommendations,
    }


def cancel_or_downgrade_subscription(
    request: CancelOrDowngradeRequest,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Executes a synthetic subscription cancellation or downgrade after HITL confirmation.

    High-stakes financial mutation protected by ADK require_confirmation=True.
    Updates the persistent synthetic subscription ledger and records an audit entry
    with redacted contact details.

    Args:
        request: Validated cancellation or downgrade instruction.

    Returns:
        Dictionary confirming action_id, monthly_savings_usd, updated status, and
        redacted recipient, or a guided error dictionary.
    """
    try:
        validated = CancelOrDowngradeRequest.model_validate(request)
    except ValidationError as exc:
        return _error_dict(
            error_code="INVALID_ACTION_PAYLOAD",
            message=f"Action payload validation failed: {exc.errors()}",
            recovery_instruction=(
                "Pass a valid subscription_id (e.g., 'SUB-102'), action ('cancel' or "
                "'downgrade'), target_tier, synthetic recipient_contact, and reason."
            ),
        )

    user_id = _get_user_id(tool_context)
    now = utc_now_iso()

    with get_connection() as conn:
        sub = conn.execute(
            "SELECT * FROM subscriptions WHERE user_id = ? AND sub_id = ?",
            (user_id, validated.subscription_id),
        ).fetchone()

        if sub is None:
            return _error_dict(
                error_code="SUBSCRIPTION_NOT_FOUND",
                message=f"No synthetic subscription found with ID '{validated.subscription_id}'.",
                recovery_instruction=(
                    "Call load_synthetic_subscriptions(include_cancelled=False) first to get "
                    "valid SUB-XXX IDs, then confirm with the user before retrying."
                ),
            )

        if sub["status"] != "active":
            return _error_dict(
                error_code="SUBSCRIPTION_ALREADY_INACTIVE",
                message=f"Subscription '{validated.subscription_id}' is already {sub['status']}.",
                recovery_instruction="Inform the user this subscription is already cancelled.",
            )

        if validated.action == "cancel":
            savings = round(float(sub["monthly_usd"]), 2)
            conn.execute(
                "UPDATE subscriptions SET status = 'cancelled', monthly_usd = 0.0, updated_at = ? WHERE sub_id = ?",
                (now, validated.subscription_id),
            )
            new_status = "cancelled"
        else:
            new_price = float(sub["downgrade_monthly_usd"])
            savings = round(max(0.0, float(sub["monthly_usd"]) - new_price), 2)
            conn.execute(
                "UPDATE subscriptions SET tier = ?, monthly_usd = ?, updated_at = ? WHERE sub_id = ?",
                (validated.target_tier, new_price, now, validated.subscription_id),
            )
            new_status = f"downgraded_to_{validated.target_tier}"

        # Load webhook key strictly via Secret Manager (never hardcoded).
        secret_id = os.environ.get("WATCHDOG_WEBHOOK_SECRET_ID", "watchdog-alert-webhook-key")
        webhook_key = get_secret(secret_id, env_fallback="WATCHDOG_WEBHOOK_KEY")
        delivery_mode = "secret_manager_webhook" if webhook_key else "synthetic_local_audit"
        redacted_contact = scrub_pii(validated.recipient_contact)

        cursor = conn.execute(
            """
            INSERT INTO watchdog_actions (
                user_id, sub_id, action, target_tier, monthly_savings_usd,
                recipient_redacted, reason, delivery_mode, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                validated.subscription_id,
                validated.action,
                validated.target_tier,
                savings,
                redacted_contact,
                scrub_pii(validated.reason),
                delivery_mode,
                now,
            ),
        )
        action_id = cursor.lastrowid

    return {
        "status": "success",
        "action_id": action_id,
        "subscription_id": validated.subscription_id,
        "subscription_name": sub["name"],
        "updated_status": new_status,
        "monthly_savings_usd": savings,
        "annual_savings_usd": round(savings * 12, 2),
        "recipient_redacted": redacted_contact,
        "delivery_mode": delivery_mode,
    }


# Explicit Human-in-the-Loop (HITL) stop requiring human confirmation before execution.
cancel_or_downgrade_subscription_tool = FunctionTool(
    func=cancel_or_downgrade_subscription,
    require_confirmation=True,
)
