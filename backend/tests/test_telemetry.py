"""Telemetry tests: tracing is opt-in and NEVER leaks secrets (fixtures only)."""

import json
import logging

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from loguru import logger as loguru_logger
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import telemetry
from app.main import app as real_app

SECRET = "fixture-secret-not-real"
PASSWORD = "fixture-password-not-real"
BEARER = "fixture-bearer-not-real"
COOKIE = "fixture-cookie-not-real"
SSN = "123-45-6789"
FIXTURES = [SECRET, PASSWORD, BEARER, COOKIE, SSN]

SENSITIVE_PATHS = [
    "/api/credentials/generate",
    "/api/v1/broker/secrets",
    "/api/v1/identities/",
]


def _dump(spans) -> str:
    """Serialise EVERYTHING observable on the spans."""
    out = []
    for s in spans:
        out.append(
            {
                "name": s.name,
                "attrs": {k: repr(v) for k, v in (s.attributes or {}).items()},
                "events": [
                    {
                        "name": e.name,
                        "attrs": {k: repr(v) for k, v in (e.attributes or {}).items()},
                    }
                    for e in s.events
                ],
                "links": [dict(lk.attributes or {}) for lk in s.links],
                "status": [str(s.status.status_code), s.status.description],
                "resource": {k: repr(v) for k, v in s.resource.attributes.items()},
            }
        )
    return json.dumps(out, default=str)


@pytest.fixture
def traced_real_app(monkeypatch):
    monkeypatch.setenv("OTEL_ENABLED", "true")
    exporter = InMemorySpanExporter()
    provider = telemetry.init_tracing(real_app, span_exporter=exporter)
    assert provider is not None
    real_app.middleware_stack = None  # rebuild stack so the middleware applies
    yield exporter
    telemetry.uninstrument(real_app)
    real_app.middleware_stack = None
    provider.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", SENSITIVE_PATHS)
async def test_no_fixture_secret_in_any_span(traced_real_app, path):
    transport = ASGITransport(app=real_app)
    async with AsyncClient(transport=transport, base_url="http://localhost") as c:
        await c.post(
            f"{path}?token={SECRET}&api_key={BEARER}",
            json={"password": PASSWORD, "value": SECRET, "ssn": SSN},
            headers={
                "Authorization": f"Bearer {BEARER}",
                "Cookie": f"session={COOKIE}",
                "X-API-Key": SECRET,
            },
        )
    spans = traced_real_app.get_finished_spans()
    assert spans, "expected at least one span"
    blob = _dump(spans)
    for fixture in FIXTURES:
        assert fixture not in blob
    urls = [
        str(v)
        for s in spans
        for k, v in s.attributes.items()
        if "url" in k or "target" in k
    ]
    assert not any("?" in u for u in urls)
    assert any(
        s.resource.attributes["service.name"] == "fuzekeys-backend" for s in spans
    )


@pytest.mark.asyncio
async def test_health_is_not_traced(traced_real_app):
    transport = ASGITransport(app=real_app)
    async with AsyncClient(transport=transport, base_url="http://localhost") as c:
        r = await c.get("/health")
    assert r.status_code == 200
    assert len(traced_real_app.get_finished_spans()) == 0


@pytest.mark.asyncio
async def test_exception_message_never_exported(monkeypatch):
    monkeypatch.setenv("OTEL_ENABLED", "1")
    small = FastAPI()

    @small.get("/api/credentials/boom/{name}")
    async def boom(name: str):
        raise ValueError(f"db failed for value={SECRET} password={PASSWORD}")

    exporter = InMemorySpanExporter()
    provider = telemetry.init_tracing(small, span_exporter=exporter)
    transport = ASGITransport(app=small, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://localhost") as c:
        r = await c.get(f"/api/credentials/boom/x?token={SECRET}")
    assert r.status_code == 500
    spans = exporter.get_finished_spans()
    blob = _dump(spans)
    for fixture in (SECRET, PASSWORD):
        assert fixture not in blob
    types = [
        e.attributes.get("exception.type")
        for s in spans
        for e in s.events
        if e.name == "exception"
    ]
    assert "ValueError" in types
    telemetry.uninstrument(small)
    provider.shutdown()


def test_disabled_installs_nothing(monkeypatch):
    monkeypatch.delenv("OTEL_ENABLED", raising=False)
    small = FastAPI()
    assert telemetry.init_tracing(small) is None
    assert not isinstance(trace.get_tracer_provider(), TracerProvider)
    assert not getattr(small, "_is_instrumented_by_opentelemetry", False)
    monkeypatch.setenv("OTEL_ENABLED", "false")
    assert telemetry.init_tracing(small) is None


def test_enabled_without_endpoint_stays_off(monkeypatch):
    monkeypatch.setenv("OTEL_ENABLED", "true")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert telemetry.init_tracing(FastAPI()) is None


def test_scrub_attributes_unit():
    out = telemetry.scrub_attributes(
        {
            "http.route": "/api/credentials/{id}",
            "http.url": f"http://localhost/api/credentials/abc?token={SECRET}",
            "http.request.header.authorization": BEARER,
            "db.statement": f"INSERT INTO t VALUES ('{SECRET}')",
            "db.system": "postgresql",
            "custom.vault_path": "secret/data/x",
            "note": f"Bearer {BEARER}",
            "http.status_code": 200,
        }
    )
    assert out["http.url"] == "http://localhost/api/credentials/{id}"
    assert "db.statement" not in out
    assert "http.request.header.authorization" not in out
    assert out["custom.vault_path"] == telemetry.REDACTED
    assert out["note"] == telemetry.REDACTED
    assert out["db.system"] == "postgresql" and out["http.status_code"] == 200


def test_trace_ids_in_logs(caplog):
    telemetry.install_log_correlation()
    provider = TracerProvider()
    tracer = provider.get_tracer("t")
    extras = []
    sink_id = loguru_logger.add(
        lambda m: extras.append(m.record["extra"]), level="INFO"
    )
    try:
        with tracer.start_as_current_span("op") as span:
            ctx = span.get_span_context()
            with caplog.at_level(logging.INFO):
                logging.getLogger("x").info("hello")
            loguru_logger.info("hello loguru")
        tid = format(ctx.trace_id, "032x")
        sid = format(ctx.span_id, "016x")
        rec = [r for r in caplog.records if r.getMessage() == "hello"][0]
        assert (rec.trace_id, rec.span_id) == (tid, sid)
        assert extras[-1]["trace_id"] == tid and extras[-1]["span_id"] == sid
        with caplog.at_level(logging.INFO):
            logging.getLogger("x").info("outside")
        outside = [r for r in caplog.records if r.getMessage() == "outside"][0]
        assert outside.trace_id == "-"
    finally:
        loguru_logger.remove(sink_id)
        provider.shutdown()


def test_log_sinks_never_render_local_variables():
    """loguru diagnose=True prints frame locals (e.g. a decrypted secret) in tracebacks."""
    import inspect

    from app.utils import logging as app_logging

    assert "diagnose=True" not in inspect.getsource(app_logging)
