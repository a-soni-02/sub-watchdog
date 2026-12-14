"""Deterministic unit tests for schemas, pantry/subscription audit math, HITL, and PII redaction."""

from pathlib import Path
from types import SimpleNamespace

from app.schemas import (
    CancelOrDowngradeRequest,
    LoadSubscriptionsRequest,
    PriceHikeTrialAuditRequest,
    SavingsPlanRequest,
    UnusedDuplicateAuditRequest,
)
from app.security import scrub_pii
from app.tools import (
    calculate_ranked_savings_opportunities,
    cancel_or_downgrade_subscription,
    cancel_or_downgrade_subscription_tool,
    detect_price_hikes_and_trial_renewals,
    detect_unused_and_duplicate_subscriptions,
    load_synthetic_subscriptions,
)


def _ctx() -> SimpleNamespace:
    return SimpleNamespace(state={"user:id": "synthetic_user_default"})


def test_load_and_detect_waste_and_price_hikes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SUB_WATCHDOG_DB_PATH", str(tmp_path / "test.db"))
    ctx = _ctx()

    loaded = load_synthetic_subscriptions(
        LoadSubscriptionsRequest(include_cancelled=False), ctx
    )
    assert loaded["status"] == "success"
    assert loaded["subscription_count"] == 8
    assert loaded["total_monthly_usd"] == 119.93

    waste = detect_unused_and_duplicate_subscriptions(
        UnusedDuplicateAuditRequest(unused_days_threshold=30), ctx
    )
    unused_ids = {s["sub_id"] for s in waste["unused_subscriptions"]}
    assert {"SUB-102", "SUB-104", "SUB-106"} == unused_ids
    assert "cloud_storage" in waste["duplicate_categories"]
    assert "music" in waste["duplicate_categories"]

    hikes = detect_price_hikes_and_trial_renewals(
        PriceHikeTrialAuditRequest(trial_renewal_window_days=7), ctx
    )
    assert hikes["price_hikes"][0]["sub_id"] == "SUB-101"
    assert hikes["expiring_trials"][0]["sub_id"] == "SUB-107"


def test_ranked_savings_respects_keep_list(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SUB_WATCHDOG_DB_PATH", str(tmp_path / "test.db"))
    ctx = _ctx()

    plan = calculate_ranked_savings_opportunities(
        SavingsPlanRequest(
            target_monthly_budget=50.0,
            essential_keep_list=["FitPulse VIP"],
        ),
        ctx,
    )
    rec_names = [r["name"] for r in plan["recommendations"]]
    assert "FitPulse VIP" not in rec_names
    assert "DailyBrief Pro Trial" in rec_names
    assert plan["potential_monthly_savings_usd"] > 0


def test_hitl_tool_and_guided_error_recovery(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SUB_WATCHDOG_DB_PATH", str(tmp_path / "test.db"))
    ctx = _ctx()

    # Verify HITL confirmation is enforced on the FunctionTool wrapper
    assert cancel_or_downgrade_subscription_tool._require_confirmation is True

    # Guided error for nonexistent ID
    missing = cancel_or_downgrade_subscription(
        CancelOrDowngradeRequest(
            subscription_id="SUB-999",
            action="cancel",
            target_tier="none",
            recipient_contact="alex.demo@example.com",
            reason="Not used",
        ),
        ctx,
    )
    assert missing["status"] == "error"
    assert "recovery_instruction" in missing

    # Successful synthetic cancellation with PII redaction
    done = cancel_or_downgrade_subscription(
        CancelOrDowngradeRequest(
            subscription_id="SUB-102",
            action="cancel",
            target_tier="none",
            recipient_contact="alex.demo@example.com",
            reason="Unused 68 days",
        ),
        ctx,
    )
    assert done["status"] == "success"
    assert done["recipient_redacted"] == "[REDACTED_EMAIL]"
    assert done["monthly_savings_usd"] == 29.99


def test_pii_redaction_scrubs_sensitive_patterns() -> None:
    raw = "Notify alex@example.com or 555-867-5309 for card 4111-1111-1111-1111"
    scrubbed = scrub_pii(raw)
    assert "alex@example.com" not in scrubbed
    assert "555-867-5309" not in scrubbed
    assert "4111-1111-1111-1111" not in scrubbed
