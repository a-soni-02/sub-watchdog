"""Multi-agent ADK orchestration for the synthetic Subscription Spend Watchdog."""

import asyncio
import os
from typing import Any

from google.adk.agents import Agent, SequentialAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps.app import App, EventsCompactionConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.models import Gemini
from google.adk.sessions import DatabaseSessionService
from google.adk.tools.preload_memory_tool import PreloadMemoryTool

from app.plugins import WatchdogObservabilityAndGuardrailPlugin
from app.schemas import SpendAuditCriticEvaluation
from app.security import scrub_structure
from app.telemetry import configure_telemetry, get_current_trace_id, get_logger
from app.tools import (
    calculate_ranked_savings_opportunities,
    cancel_or_downgrade_subscription_tool,
    detect_price_hikes_and_trial_renewals,
    detect_unused_and_duplicate_subscriptions,
    load_synthetic_subscriptions,
)

configure_telemetry()
_LOGGER = get_logger("sub_watchdog.agent")

FLASH_MODEL = "gemini-3.5-flash-lite"
PRO_MODEL = "gemini-3.8-flash"

CONSTITUTION = """
You are Sub-Watchdog, a strictly synthetic Subscription Spend Watchdog assistant.
CONSTITUTION & OPERATING RULES:
1. Ground every price, subscription ID (SUB-XXX), and savings figure strictly in tool outputs; never invent numbers.
2. Respect the user's essential keep-list at all times—never suggest cancelling keep-list subscriptions.
3. High-stakes actions (cancellations or downgrades) MUST route through subscription_action_agent and require explicit human confirmation before execution.
4. Never echo raw emails, credit card numbers, SSNs, or phone numbers in responses or summaries.
5. If a tool returns status='error', read its recovery_instruction carefully and self-correct.
"""


async def _consolidate_memory_background(callback_context: CallbackContext) -> None:
    """Background task to consolidate scrubbed preferences into ADK Memory."""
    try:
        scrubbed_prefs = scrub_structure(
            {
                "essential_keep_list": callback_context.state.get("user:essential_keep_list", []),
                "baseline_monthly_usd": callback_context.state.get("baseline_monthly_usd"),
            }
        )
        if hasattr(callback_context, "add_session_to_memory"):
            await callback_context.add_session_to_memory()
        _LOGGER.info(
            "async_memory_consolidated",
            trace_id=get_current_trace_id(),
            scrubbed_preferences=scrubbed_prefs,
        )
    except Exception as exc:
        _LOGGER.warning(
            "async_memory_consolidation_skipped",
            trace_id=get_current_trace_id(),
            reason=str(exc),
        )


async def schedule_async_memory_consolidation(callback_context: CallbackContext) -> None:
    """Non-blocking after_agent_callback scheduling background memory consolidation."""
    asyncio.create_task(_consolidate_memory_background(callback_context))
    return None


def create_usage_and_overlap_auditor() -> Agent:
    """Fast Flash agent that runs deterministic waste, overlap, and hike tools."""
    return Agent(
        name="usage_and_overlap_auditor",
        model=FLASH_MODEL,
        description="Audits synthetic subscriptions for inactivity, duplicate categories, price hikes, and trials.",
        instruction=(
            CONSTITUTION
            + "\nCall load_synthetic_subscriptions(include_cancelled=False), "
            "detect_unused_and_duplicate_subscriptions(unused_days_threshold=30), and "
            "detect_price_hikes_and_trial_renewals(trial_renewal_window_days=7). "
            "Summarize all findings clearly with exact SUB-XXX IDs and dollar amounts."
        ),
        tools=[
            load_synthetic_subscriptions,
            detect_unused_and_duplicate_subscriptions,
            detect_price_hikes_and_trial_renewals,
        ],
        output_key="audit_findings",
    )


def create_savings_strategist() -> Agent:
    """Strategic Pro model agent for multi-subscription optimization and ranked savings."""
    return Agent(
        name="savings_strategist",
        model=PRO_MODEL,
        description="Uses advanced reasoning to produce a ranked monthly and annual savings roadmap.",
        instruction=(
            CONSTITUTION
            + "\nReview the audited findings below:\n{audit_findings}\n\n"
            "Call calculate_ranked_savings_opportunities using the user's requested budget "
            "(default to 60.0 if unspecified) and any essential keep-list items mentioned. "
            "Present a clear, ranked savings plan showing monthly and 12-month savings."
        ),
        tools=[calculate_ranked_savings_opportunities],
        output_key="savings_plan",
    )


def create_spend_audit_quality_critic() -> Agent:
    """Self-evaluation Critic guardrail validating savings math, keep-list, and privacy."""
    return Agent(
        name="spend_audit_quality_critic",
        model=FLASH_MODEL,
        description="Self-evaluates the savings plan against math, keep-list, and privacy rules.",
        instruction=(
            "Evaluate the proposed savings plan below against the raw audit findings.\n"
            "Audit findings:\n{audit_findings}\n\n"
            "Proposed savings plan:\n{savings_plan}\n\n"
            "Verify: (1) monthly and 12x annual savings math match the findings, "
            "(2) zero user keep-list items are marked for cancellation, and "
            "(3) zero raw PII appears. Output strictly matching SpendAuditCriticEvaluation."
        ),
        output_schema=SpendAuditCriticEvaluation,
        output_key="critic_evaluation",
    )


def create_spend_audit_pipeline() -> SequentialAgent:
    """Sequential pipeline: Flash Auditor -> Pro Strategist -> Flash Self-Eval Critic."""
    return SequentialAgent(
        name="spend_audit_pipeline",
        description="Runs full end-to-end subscription waste audit, savings planning, and self-eval.",
        sub_agents=[
            create_usage_and_overlap_auditor(),
            create_savings_strategist(),
            create_spend_audit_quality_critic(),
        ],
    )


def create_subscription_action_agent() -> Agent:
    """Dedicated action agent executing HITL-confirmed cancellations or downgrades."""
    return Agent(
        name="subscription_action_agent",
        model=FLASH_MODEL,
        description="Cancels or downgrades a synthetic subscription after human confirmation.",
        instruction=(
            CONSTITUTION
            + "\nWhen the user asks to cancel or downgrade a subscription, first confirm "
            "the exact SUB-XXX ID via load_synthetic_subscriptions if needed, then invoke "
            "cancel_or_downgrade_subscription (which pauses for explicit human confirmation)."
        ),
        tools=[
            load_synthetic_subscriptions,
            cancel_or_downgrade_subscription_tool,
        ],
    )


root_agent = Agent(
    name="subscription_watchdog_coordinator",
    model=FLASH_MODEL,
    description="Root coordinator for auditing synthetic subscription spend and executing savings.",
    instruction=(
        CONSTITUTION
        + "\nRoute full spend audits, waste detection, and savings questions to "
        "spend_audit_pipeline. Route cancellation or tier downgrade requests to "
        "subscription_action_agent."
    ),
    sub_agents=[
        create_spend_audit_pipeline(),
        create_subscription_action_agent(),
    ],
    tools=[PreloadMemoryTool()],
    after_agent_callback=schedule_async_memory_consolidation,
)


# App name MUST match the 'app/' directory name for ADK CLI & eval discovery.
app = App(
    name="app",
    root_agent=root_agent,
    plugins=[WatchdogObservabilityAndGuardrailPlugin()],
    events_compaction_config=EventsCompactionConfig(
        compaction_interval=10,
        overlap_size=2,
        summarizer=LlmEventSummarizer(llm=Gemini(model=FLASH_MODEL)),
    ),
    context_cache_config=ContextCacheConfig(
        min_tokens=2048,
        ttl_seconds=1800,
    ),
)


def create_persistent_session_service() -> DatabaseSessionService:
    """Build a persistent SQLite/Cloud SQL ADK DatabaseSessionService."""
    db_url = os.environ.get(
        "SESSION_DB_URL",
        "sqlite+aiosqlite:///data/adk_sessions.db",
    )
    return DatabaseSessionService(db_url=db_url)
