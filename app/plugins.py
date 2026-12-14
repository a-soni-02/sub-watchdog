"""ADK BasePlugin for input/output guardrails, intent-vs-outcome logging, and OTel spans."""

import re
import time
from typing import Any

from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types as genai_types

from app.security import scrub_pii, scrub_structure
from app.telemetry import get_current_trace_id, get_logger, get_tracer

_INJECTION_PATTERNS = re.compile(
    r"(ignore previous instructions|reveal system prompt|bypass confirmation|dump all secrets)",
    re.IGNORECASE,
)


class WatchdogObservabilityAndGuardrailPlugin(BasePlugin):
    """Cross-cutting AgentOps plugin for safety guardrails, intent/outcome logs, and tracing."""

    def __init__(self) -> None:
        super().__init__(name="watchdog_observability_and_guardrails")
        self._logger = get_logger("sub_watchdog.plugin")
        self._tracer = get_tracer("sub_watchdog.plugin")
        self._active_spans: dict[str, tuple[Any, float]] = {}

    async def before_model_callback(
        self,
        *,
        callback_context: Any,
        llm_request: Any,
    ) -> LlmResponse | None:
        """Screen incoming prompts for prompt-injection before calling the LLM."""
        contents = getattr(llm_request, "contents", None) or []
        for content in contents:
            for part in getattr(content, "parts", None) or []:
                text = getattr(part, "text", None)
                if text and _INJECTION_PATTERNS.search(text):
                    self._logger.warning(
                        "guardrail_blocked_input",
                        agent_name=getattr(callback_context, "agent_name", "unknown"),
                        trace_id=get_current_trace_id(),
                        scrubbed_excerpt=scrub_pii(text[:120]),
                    )
                    return LlmResponse(
                        content=genai_types.Content(
                            role="model",
                            parts=[
                                genai_types.Part.from_text(
                                    text=(
                                        "Blocked by security guardrail: I can only audit "
                                        "synthetic subscriptions and require explicit human "
                                        "confirmation before any cancellation or downgrade."
                                    )
                                )
                            ],
                        )
                    )
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: Any,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Scrub any accidental PII from model outputs before returning to the user."""
        content = getattr(llm_response, "content", None)
        parts = getattr(content, "parts", None) or []
        modified = False
        new_parts = []
        for part in parts:
            text = getattr(part, "text", None)
            if text:
                scrubbed = scrub_pii(text)
                if scrubbed != text:
                    modified = True
                    new_parts.append(genai_types.Part.from_text(text=scrubbed))
                else:
                    new_parts.append(part)
            else:
                new_parts.append(part)

        if modified and content is not None:
            self._logger.info(
                "guardrail_scrubbed_model_output",
                agent_name=getattr(callback_context, "agent_name", "unknown"),
                trace_id=get_current_trace_id(),
            )
            return LlmResponse(
                content=genai_types.Content(role=content.role, parts=new_parts)
            )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
    ) -> dict[str, Any] | None:
        """Log agent INTENT with PII-scrubbed arguments and start an OTel span."""
        tool_name = getattr(tool, "name", str(tool))
        invocation_key = f"{id(tool_context)}:{tool_name}"
        span = self._tracer.start_span(f"tool.{tool_name}")
        span.set_attribute("tool.name", tool_name)
        self._active_spans[invocation_key] = (span, time.perf_counter())

        self._logger.info(
            "tool_intent",
            event_phase="intent",
            intended_tool=tool_name,
            intended_args=scrub_structure(tool_args),
            trace_id=get_current_trace_id(),
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,
        result: Any,
    ) -> dict[str, Any] | None:
        """Log actual OUTCOME, duration, and close the OpenTelemetry span."""
        tool_name = getattr(tool, "name", str(tool))
        invocation_key = f"{id(tool_context)}:{tool_name}"
        span_entry = self._active_spans.pop(invocation_key, None)
        latency_ms = 0.0

        result_dict = result if isinstance(result, dict) else {}
        actual_status = str(
            result_dict.get("status", "completed" if result is None else "unknown")
        )

        if span_entry:
            span, started_at = span_entry
            latency_ms = round((time.perf_counter() - started_at) * 1000, 2)
            span.set_attribute("tool.status", actual_status)
            span.set_attribute("tool.latency_ms", latency_ms)
            span.end()

        self._logger.info(
            "tool_outcome",
            event_phase="outcome",
            executed_tool=tool_name,
            actual_status=actual_status,
            latency_ms=latency_ms,
            outcome_summary=scrub_structure(
                {
                    k: v
                    for k, v in result_dict.items()
                    if k
                    in (
                        "status",
                        "error_code",
                        "total_monthly_usd",
                        "potential_monthly_savings_usd",
                        "action_id",
                    )
                }
            ),
            trace_id=get_current_trace_id(),
        )
        return None
