# Backend observability (OpenTelemetry traces)

The FastAPI backend can emit traces as service `fuzekeys-backend`. It is
**off by default**; merging the code changes nothing at runtime.

## Safety model

FuzeKeys handles secrets, vault contents and PII, so every span passes through a
scrubber (`backend/app/telemetry.py`) before any exporter sees it:

- No request/response bodies or headers; no cookies.
- URL query strings and userinfo are stripped; the route template replaces the raw path.
- DB statements and bound parameters are dropped.
- Exception **messages, stacktraces and status descriptions are dropped on every
  route** (only `exception.type` is kept). Messages commonly echo values (driver
  errors repeat bound parameters), and a global rule cannot be bypassed by a new route.
- Attributes whose key looks sensitive (authorization, cookie, token, secret,
  password, key, value, ssn, card, vault, macaroon, ...) or whose value looks
  sensitive (JWT, bearer, vault token, SSN, card number, email, long opaque
  strings) are replaced with `[REDACTED]`.
- Health/docs/metrics endpoints are not traced.
- Log lines gain `trace_id` / `span_id` (ids only) for correlation.

Tests: `backend/tests/test_telemetry.py` (fixture secrets only).

## Enable

Helm values (`deploy/helm/fuzekeys/values.yaml`):

```yaml
telemetry:
  enabled: true
  otlpEndpoint: "http://<otel-collector-svc>.<ns>.svc.cluster.local:4318"  # OTLP/HTTP base
```

or env on the backend: `OTEL_ENABLED=true`, `OTEL_EXPORTER_OTLP_ENDPOINT=<base url>`.
If enabled without an endpoint, tracing stays off and a warning is logged.
The collector Service name is the FuzeInfra convention and must be confirmed by
the FuzeInfra owners; it is intentionally not hard-coded here.

## Post-deploy verification

1. After Argo syncs, check the backend log line `tracing enabled service=fuzekeys-backend`.
2. Generate traffic (any non-health API call).
3. Run the read-only `cluster-query.yml` workflow to query Tempo for
   `{ resource.service.name = "fuzekeys-backend" }` and confirm traces appear
   with route-template names (e.g. `GET /api/credentials/...`).
4. Spot-check a trace: no `http.request.header.*`, no `db.statement`, no query
   strings in `http.url`, exceptions show type only.
5. Take a trace id from a backend log line (`trace_id=...`) and confirm it exists in Tempo.
