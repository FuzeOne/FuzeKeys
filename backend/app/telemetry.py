"""OpenTelemetry tracing for the FuzeKeys backend, with a hard scrubbing layer.

FuzeKeys handles secrets, vault contents and PII. The invariant here is that
NONE of that may reach a span (name, attribute, event, link, status) or a log
line via telemetry. The design is fail-closed:

* Tracing is OFF unless ``OTEL_ENABLED`` is truthy AND an exporter endpoint is
  configured (``OTEL_EXPORTER_OTLP_ENDPOINT``). Merging this is a no-op.
* Every span passes through the scrubbing processor before it reaches any
  exporter. It rebuilds each finished span with sanitised fields, so it is
  independent of the sampler and of whichever instrumentation produced the data.
* Exception *messages*, stacktraces and status descriptions are dropped
  GLOBALLY (only ``exception.type`` is kept). Messages routinely embed values
  (SQL driver errors echo bound parameters, validation errors echo the rejected
  input); deciding per route which are "safe" is exactly the mistake this
  avoids, and a global rule cannot be bypassed by a new route.
* DB statements and bound parameters are dropped; header/cookie/body attributes
  are dropped; URL query strings and userinfo are stripped.
* The provider is NOT installed as the global provider; it is handed explicitly
  to the instrumentors, so nothing else in the process can bypass the scrubber.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit, urlunsplit

from opentelemetry import trace

SERVICE_NAME = "fuzekeys-backend"
REDACTED = "[REDACTED]"

# Paths that never get a span (probes, docs, metrics).
EXCLUDED_URLS = "/health,/healthz,/livez,/readyz,/metrics,/docs,/redoc,/openapi.json"

_TRUTHY = {"1", "true", "yes", "on"}

# Attribute keys that are sensitive by name (case-insensitive substring match).
_SENSITIVE_KEY = re.compile(
    r"authorization|cookie|token|secret|passw|pwd|credential|key|value|ssn|"
    r"card|cvv|vault|macaroon|otp|bearer|session|private|signature|jwt|"
    r"header|body|payload|param|statement|query|email|phone|address|birth|"
    r"dob|iban",
    re.IGNORECASE,
)

# Exact structural keys that are safe even though they contain a word above.
_SAFE_KEYS = frozenset(
    {
        "http.route",
        "http.method",
        "http.request.method",
        "http.status_code",
        "http.response.status_code",
        "http.scheme",
        "http.flavor",
        "http.server_name",
        "net.host.port",
        "net.peer.port",
        "server.port",
        "network.protocol.version",
        "db.system",
        "db.name",
        "db.operation",
        "db.operation.name",
        "db.collection.name",
        "exception.type",
        "asgi.event.type",
        "service.name",
        "service.version",
    }
)

# Sensitive-looking VALUES, regardless of key.
_SENSITIVE_VALUE = re.compile(
    r"(?:"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"  # JWT
    r"|\bBearer\s+\S+"
    r"|\bBasic\s+[A-Za-z0-9+/=]{8,}"
    r"|\b(?:hvs|hvb)\.[A-Za-z0-9]{16,}"  # vault tokens
    r"|\bsk-[A-Za-z0-9_-]{16,}"  # api keys
    r"|\b\d{3}-\d{2}-\d{4}\b"  # SSN
    r"|\b(?:\d[ -]?){13,19}\b"  # card-like digit runs
    r"|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"  # email
    r"|[A-Za-z0-9+/_-]{32,}={0,2}"  # long opaque token / base64 / hex
    r")"
)

_URL_KEYS = frozenset({"http.url", "url.full", "http.target", "url.path", "http.path"})
_DROP_PREFIXES = (
    "db.statement",
    "db.query",
    "db.sql",
    "db.operation.parameter",
    "db.parameters",
    "http.request.body",
    "http.response.body",
    "http.request.header",
    "http.response.header",
    "url.query",
)


def _clean_url(value: str, route: Optional[str]) -> str:
    """Drop query, fragment and userinfo; prefer the route template for path."""
    try:
        parts = urlsplit(value)
    except ValueError:
        return REDACTED
    netloc = parts.netloc.rsplit("@", 1)[-1]
    path = route if route and parts.path else parts.path
    return urlunsplit((parts.scheme, netloc, path, "", ""))


def _scrub_value(value: Any) -> Any:
    if isinstance(value, str):
        return REDACTED if _SENSITIVE_VALUE.search(value) else value
    if isinstance(value, (list, tuple)):
        return type(value)(_scrub_value(v) for v in value)
    return value


def scrub_attributes(attrs: Optional[Mapping[str, Any]]) -> dict:
    """Return a sanitised copy of an attribute mapping."""
    out: dict = {}
    if not attrs:
        return out
    route = attrs.get("http.route")
    route = route if isinstance(route, str) else None
    for key, value in attrs.items():
        k = str(key)
        if k.startswith(_DROP_PREFIXES):
            continue
        if k.startswith("exception.") and k != "exception.type":
            continue
        if k in _URL_KEYS and isinstance(value, str):
            cleaned = _clean_url(value, route)
            out[k] = REDACTED if _SENSITIVE_VALUE.search(cleaned) else cleaned
            continue
        if k not in _SAFE_KEYS and _SENSITIVE_KEY.search(k):
            out[k] = REDACTED
            continue
        out[k] = _scrub_value(value)
    return out


def scrub_name(name: str) -> str:
    return REDACTED if _SENSITIVE_VALUE.search(name or "") else name


def _scrub_span(span):
    """Build a sanitised ReadableSpan copy of a finished span."""
    from opentelemetry.sdk.trace import Event, ReadableSpan
    from opentelemetry.trace import Link, Status

    events = [
        Event(
            name=scrub_name(e.name),
            attributes=scrub_attributes(e.attributes),
            timestamp=e.timestamp,
        )
        for e in (span.events or ())
    ]
    links = [
        Link(lk.context, scrub_attributes(lk.attributes)) for lk in (span.links or ())
    ]
    # Status description is free text (often str(exception)); keep only the code.
    status = Status(span.status.status_code) if span.status is not None else None
    return ReadableSpan(
        name=scrub_name(span.name),
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=scrub_attributes(span.attributes),
        events=events,
        links=links,
        kind=span.kind,
        status=status,
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


def make_scrubbing_processor(delegate):
    """Wrap a SpanProcessor so everything it receives is scrubbed first."""
    from opentelemetry.sdk.trace import SpanProcessor

    class ScrubbingSpanProcessor(SpanProcessor):
        def __init__(self, inner):
            self._inner = inner

        def on_start(self, span, parent_context=None):
            self._inner.on_start(span, parent_context)

        def on_end(self, span):
            try:
                clean = _scrub_span(span)
            except Exception:  # fail closed: never export an unscrubbed span
                logging.getLogger(__name__).error("span scrub failed; span dropped")
                return
            self._inner.on_end(clean)

        def shutdown(self):
            self._inner.shutdown()

        def force_flush(self, timeout_millis: int = 30000):
            return self._inner.force_flush(timeout_millis)

    return ScrubbingSpanProcessor(delegate)


def tracing_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return env.get("OTEL_ENABLED", "").strip().lower() in _TRUTHY


def init_tracing(app, span_exporter=None):
    """Instrument ``app`` if enabled; return the TracerProvider or None.

    ``span_exporter`` is a test seam; production builds an OTLP/HTTP exporter
    that reads OTEL_EXPORTER_OTLP_ENDPOINT itself.
    """
    log = logging.getLogger(__name__)
    if not tracing_enabled():
        return None
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if span_exporter is None and not endpoint:
        log.warning(
            "OTEL_ENABLED set but OTEL_EXPORTER_OTLP_ENDPOINT empty; tracing off"
        )
        return None

    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

    resource = Resource.create(
        {
            "service.name": SERVICE_NAME,
            "service.version": os.environ.get("APP_VERSION", "unknown"),
            "deployment.environment": os.environ.get("ENVIRONMENT", "unknown"),
        }
    )
    provider = TracerProvider(resource=resource)
    if span_exporter is not None:
        inner = SimpleSpanProcessor(span_exporter)
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )

        inner = BatchSpanProcessor(OTLPSpanExporter())
    provider.add_span_processor(make_scrubbing_processor(inner))

    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=provider,
        excluded_urls=EXCLUDED_URLS,
        exclude_spans=["receive", "send"],
    )
    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    except Exception:  # optional; URL is scrubbed on export anyway
        log.warning("httpx instrumentation unavailable")
    log.info("tracing enabled service=%s", SERVICE_NAME)
    return provider


def uninstrument(app) -> None:
    """Undo instrumentation (used by tests)."""
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.uninstrument_app(app)
    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        HTTPXClientInstrumentor().uninstrument()
    except Exception:
        pass


# --------------------------------------------------------------------------
# Log correlation: trace_id / span_id only, never values.
# --------------------------------------------------------------------------
def current_trace_ids() -> tuple:
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid:
        return "-", "-"
    return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")


_factory_installed = False


def install_log_correlation() -> None:
    """Add trace_id/span_id to stdlib LogRecords and loguru ``extra``. Idempotent."""
    global _factory_installed
    if not _factory_installed:
        old_factory = logging.getLogRecordFactory()

        def factory(*args: Any, **kwargs: Any):
            record = old_factory(*args, **kwargs)
            record.trace_id, record.span_id = current_trace_ids()
            return record

        logging.setLogRecordFactory(factory)
        _factory_installed = True

    from loguru import logger

    def patcher(record):
        record["extra"]["trace_id"], record["extra"]["span_id"] = current_trace_ids()

    logger.configure(patcher=patcher)
