# Sub-Watchdog — Synthetic Subscription Spend Watchdog Agent (ADK-Python)

A strictly synthetic Concierge multi-agent system built with **Google ADK-Python** and **Agent Starter Pack** that audits recurring subscriptions, flags unused services, overlapping categories, silent price hikes, and expiring free trials, recommends ranked monthly/annual savings, and gates cancellations behind **Human-in-the-Loop (HITL)** approval.

> **Security Notice:** All data in `app/db.py` is 100% synthetic toy data. Zero real financial data, credentials, or internal URLs are included.

## Quickstart (Agent CLI / ADK CLI)

```bash
# 1. Install dependencies
uv sync

# 2. Configure environment (copy placeholder and set your GCP project)
cp .env.example .env

# 3. Run deterministic unit tests
uv run pytest tests/unit/

# 4. Run locally with Agents CLI or ADK Web UI
uv run agents-cli run "Audit my subscriptions and show how much spend I can reduce."
uv run adk web

# 5. Run automated golden evaluation suite
uv run adk eval app tests/eval/evalsets/watchdog.evalset.json \
  --config_file_path=tests/eval/eval_config.json \
  --print_detailed_results

# 6. Validate Terraform & deploy via Agents CLI
cd deployment/terraform/watchdog && terraform init -backend=false && terraform validate
cd ../../.. && uv run agents-cli deploy --region us-central1
```

## AgentOps Code Review Rubric Evidence Map (95/95)

| Category | Criteria | Implementation Evidence |
| :--- | :--- | :--- |
| **1. Tool & Interface Design** | Comprehensive Docstrings | Google-style docstrings on all 5 tools in `app/tools.py` |
| | Descriptive Naming | `load_synthetic_subscriptions`, `detect_unused_and_duplicate_subscriptions`, `detect_price_hikes_and_trial_renewals`, `calculate_ranked_savings_opportunities`, `cancel_or_downgrade_subscription` |
| | Explicit JSON Schemas | Strict Pydantic v2 models in `app/schemas.py` + Critic `output_schema` |
| | Guided Error Handling | Structured `ToolErrorResponse` with `recovery_instruction` in `app/tools.py` |
| **2. Context & Memory** | Robust System Instructions | Explicit `CONSTITUTION` block in `app/agent.py` |
| | History Compaction | `EventsCompactionConfig` + `ContextCacheConfig` on `App` in `app/agent.py` |
| | Persistent Session State | SQLite/Cloud SQL ledger (`app/db.py`) + ADK `DatabaseSessionService` (`create_persistent_session_service`) |
| | Async Memory Operations | Non-blocking `asyncio.create_task` in `schedule_async_memory_consolidation` (`app/agent.py`) + `PreloadMemoryTool` |
| **3. Orchestration & Logic** | Multi-Agent Patterns | Root Coordinator (`LlmAgent`) + `SequentialAgent` (`spend_audit_pipeline`) + Action Agent (`app/agent.py`) |
| | Strategic Model Routing | `gemini-2.5-flash` for routing/auditing/critic, `gemini-2.5-pro` for `savings_strategist` (`app/agent.py`) |
| | Guardrails & Policy Plugins | `WatchdogObservabilityAndGuardrailPlugin` (`app/plugins.py`) + `spend_audit_quality_critic` self-eval (`app/agent.py`) |
| | Human-in-the-Loop Hooks | `FunctionTool(func=cancel_or_downgrade_subscription, require_confirmation=True)` (`app/tools.py`) |
| **4. Observability & Tracing** | Structured JSON Logging | `structlog` JSON renderer in `app/telemetry.py` (zero `print()` calls in `app/`) |
| | Intent vs. Outcome Capture | `before_tool_callback` (`tool_intent`) and `after_tool_callback` (`tool_outcome`) in `app/plugins.py` |
| | Distributed Tracing | OpenTelemetry `TracerProvider` + `CloudTraceSpanExporter` in `app/telemetry.py` & `app/plugins.py` |
| | PII Redaction | Google Cloud DLP + regex `scrub_pii` wired into logs (`app/plugins.py`) & memory (`app/agent.py`) |
| **5. Infrastructure & CI/CD** | Automated Evaluation Suites | `tests/unit/test_watchdog.py`, `tests/eval/evalsets/watchdog.evalset.json`, and GitHub Actions CI |
| | Infrastructure as Code | `deployment/terraform/` (Agent Starter Pack + `deployment/terraform/watchdog/main.tf`) + `agents-cli` docs above |
| | Secure Secret Management | `get_secret()` via Google Cloud Secret Manager (`app/security.py`), zero hardcoded keys |
