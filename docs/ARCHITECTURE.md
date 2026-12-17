# Architecture

APIMon is a single deployable service composed of clearly separated modules.

```text
apimon/
  main.py          FastAPI application factory, SPA fallback, lifespan workers
  cli/             Typer CLI: init, start, scan, status, doctor, demo, export, backup, license
  api/             Versioned REST routers, SSE stream, SDK ingest endpoint
  core/            Settings, branding, errors, logging, security, licensing
  db/              Async engine/session, SQLAlchemy models, repositories, migrations
  scanner/         Safe acquisition, stack detection, spec parsers, extractors, diffing
  monitor/         SSRF guard, check runner, scheduler, rollups, retention
  incidents/       Health state machine, incident lifecycle and grouping
  alerts/          Rule engine, channel plugins, templates, delivery worker
  discovery/       URL-first discovery: scope/verification, safe fetcher, static/JS/browser analysis, clustering, baselines, scoring, jobs and scheduler
  ingest/          SDK batch validation, idempotency, batch writer
  web/             Built React SPA served as static files
  demo/            Deterministic demo dataset and traffic simulator
frontend/          React + TypeScript + Vite source
sdks/              python/, node/, php/ SDK packages
tools/license-gen/ Private license-signing CLI (never shipped)
```

## Data flow

1. The onboarding wizard can start either from a **website URL** (URL-first discovery:
   passive static/JS analysis, verified browser capture and GET/HEAD baselines, review
   and one-click activation — see [DISCOVERY.md](DISCOVERY.md)) or from a repository,
   where APIMon safely acquires the source, extracts endpoint candidates from specs and
   source, merges them into an API catalog and stores a scan diff for review.
2. The embedded scheduler claims due endpoint configs, runs SSRF-guarded HTTP checks
   with `httpx`, stores raw results and updates rollups.
3. Raw results and real-traffic batches feed the incident state machine. State
   transitions evaluate alert rules, apply hygiene (dedup, cooldown, quiet hours and
   maintenance), and enqueue deliveries to SMTP or signed webhooks.
4. The React dashboard consumes `/api/v1`, listens to `/api/v1/events` via SSE, and
   falls back to refetch-on-reconnect.

## Runtime guarantees

- Every external call has a timeout.
- Background work runs in independent asyncio tasks and never blocks request handling.
- Background workers start in the FastAPI lifespan and stop gracefully.
- SQLite runs in WAL mode with a busy timeout; PostgreSQL is selected with `DATABASE_URL`.
- Secrets are encrypted with Fernet and never returned in API responses or logs.
- Scanned repositories are never executed, imported, installed or built.
