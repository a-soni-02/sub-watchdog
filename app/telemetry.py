"""Structured JSON logging (structlog) and OpenTelemetry distributed tracing."""

import logging
import os

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
import structlog

_TELEMETRY_INITIALIZED = False


def configure_telemetry() -> None:
    """Initialize structured JSON logging and OpenTelemetry Cloud Trace once."""
    global _TELEMETRY_INITIALIZED
    if _TELEMETRY_INITIALIZED:
        return

    logging.basicConfig(format="%(message)s", level=logging.INFO)
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.stdlib.add_log_level,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    if os.environ.get("OTEL_SDK_DISABLED", "false").lower() != "true":
        resource = Resource.create({"service.name": "sub-watchdog-adk"})
        provider = TracerProvider(resource=resource)
        if os.environ.get("OTEL_TRACES_EXPORTER") == "google_cloud_trace":
            try:
                from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

                provider.add_span_processor(BatchSpanProcessor(CloudTraceSpanExporter()))
            except Exception:
                # Keep local in-process spans active if GCP credentials are absent offline.
                pass
        trace.set_tracer_provider(provider)

    _TELEMETRY_INITIALIZED = True


def get_logger(name: str = "sub_watchdog") -> structlog.stdlib.BoundLogger:
    """Return a structured JSON logger."""
    configure_telemetry()
    return structlog.get_logger(name)


def get_tracer(name: str = "sub_watchdog") -> trace.Tracer:
    """Return an OpenTelemetry tracer linked to the configured provider."""
    configure_telemetry()
    return trace.get_tracer(name)


def get_current_trace_id() -> str:
    """Return hex OpenTelemetry trace_id for log-to-trace correlation."""
    span = trace.get_current_span()
    ctx = span.get_span_context() if span else None
    if ctx and ctx.is_valid:
        return f"{ctx.trace_id:032x}"
    return "no-active-trace"
