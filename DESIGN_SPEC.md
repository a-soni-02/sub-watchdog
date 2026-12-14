# DESIGN_SPEC.md — Subscription Spend Watchdog (`sub-watchdog`)

## Overview
`sub-watchdog` is a strictly synthetic Concierge multi-agent application built with Google ADK-Python. It audits synthetic recurring subscriptions, flags unused services, duplicate categories, silent price hikes, and expiring free trials, recommends ranked monthly and annual savings, and executes synthetic cancellation or downgrade actions only after explicit Human-in-the-Loop (HITL) approval.

## Architecture & Sub-Agents
- `subscription_watchdog_coordinator` (`LlmAgent`, `gemini-2.5-flash`): Root router loading cross-session keep-list preferences via `PreloadMemoryTool` and consolidating memories asynchronously via `asyncio.create_task`.
- `spend_audit_pipeline` (`SequentialAgent`):
  1. `usage_and_overlap_auditor` (`gemini-2.5-flash`): Runs deterministic audit tools over persistent SQLite/Cloud SQL subscriptions.
  2. `savings_strategist` (`gemini-2.5-pro`): Synthesizes a ranked monthly/annual savings roadmap respecting budget targets and user keep-list items.
  3. `spend_audit_quality_critic` (`gemini-2.5-flash`, `output_schema=SpendAuditCriticEvaluation`): Self-evaluation guardrail checking savings math, keep-list compliance, and zero PII leakage.
- `subscription_action_agent` (`gemini-2.5-flash`): Executes `cancel_or_downgrade_subscription` wrapped in `FunctionTool(..., require_confirmation=True)` (HITL).

## Constraints & Safety Rules
- Never cancel or downgrade any subscription without explicit human confirmation.
- Scrub emails, phone numbers, card numbers, SSNs, and tokens via Google Cloud DLP (with local regex fallback) before logging or saving memory.
- Load external notification/webhook keys exclusively from Google Cloud Secret Manager (zero hardcoded secrets).
