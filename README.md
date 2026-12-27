# APIMon

**Give us your website URL — or your GitHub URL. We find your APIs, watch them 24/7, and tell you the moment they break.**

APIMon is a self-hosted, install-and-go API monitoring platform. Paste a website URL and it discovers the public API surface from OpenAPI/Swagger specs, pages, forms, JavaScript bundles, and an optional sandboxed headless browser — or scan a repository statically for a deeper code-level catalog. Review evidence and confidence, start monitoring in one click, and get alerted by email and signed webhooks — all behind a premium dark/light dashboard you can white-label.

![APIMon overview dashboard](docs/screenshots/overview-dark.png)

<p align="center"><sub>Overview · <a href="docs/screenshots/discovery-dark.png">Discovery</a> · <a href="docs/screenshots/endpoints-dark.png">Endpoints</a> · <a href="docs/screenshots/alerts-dark.png">Alerts</a> · <a href="docs/screenshots/overview-light.png">Light theme</a> — captured from the seeded demo workspace.</sub></p>

## How it fits together

```mermaid
flowchart TD
    W[Website URL] --> D[Discovery]
    G[Repository] --> S[Scanner]
    D --> C[API catalog]
    S --> C
    C --> M[Scheduled checks]
    M --> I[Incidents]
    K[SDK: real traffic] --> I
    I --> R[Alert rules]
    R --> E[Email]
    R --> H[Signed webhooks]
    M --> DB[(SQLite or PostgreSQL)]
    I --> DB
    DB --> A[FastAPI]
    A -->|live events| B[React dashboard]
```

## Quick start

With Docker:

```bash
git clone https://github.com/Athaher-Sayem/API_MONITORING.git
cd API_MONITORING
docker compose up --build        # then open http://localhost:8000
```

Or with Python 3.11+ and Node.js 22 (Node is needed only to build the dashboard):

```bash
git clone https://github.com/Athaher-Sayem/API_MONITORING.git
cd API_MONITORING
python scripts/build_frontend.py
pip install .
apimon init https://github.com/acme/orders-api
apimon start
```

> **Do not run `pip install apimon`.** That name on PyPI belongs to a different project.
> APIMon is not on PyPI, npm or Packagist.

`apimon init` clones the repository shallowly, detects the stack, extracts endpoints from specs and source, builds the catalog, and prints a confidence summary. `apimon start` launches the API, embedded scheduler, and alert worker, then prints the dashboard URL.

On first visit, the onboarding wizard defaults to **Website URL**: enter your site, review the discovered APIs with evidence and confidence, choose endpoints to monitor, set the base URL and optional auth, and connect email alerts. Repository scanning (GitHub or ZIP) remains available as a second tab for a deeper source-level catalog.

### URL-first discovery

Give APIMon only a URL — no repository required:

```text
Website URL → scope + ownership verification → static pages/specs/forms → JavaScript bundles
→ optional sandboxed Chromium pass → URL-template clustering → safe GET/HEAD baselines
→ review diff with evidence → one-click monitor → scheduled re-scans
```

- Finds APIs from `robots.txt`/`sitemap.xml`, OpenAPI/Swagger locations, GraphQL indicators, page links/forms, inline scripts and JS bundles (`fetch`, `axios`, XHR and path templates), and client-rendered network traffic captured in an isolated headless browser.
- Groups concrete URLs into templates (`/orders/123` → `/orders/{id}`), deduplicates across sources, scores `high`/`medium`/`low` confidence, and records evidence (spec URL, JS file/line, browser response, or probe).
- Runs safe GET/HEAD baseline probes only, learns expected status codes and JSON response shape, and detects SPA/soft-404 fallbacks. Write methods are never called and are added paused until explicitly acknowledged.
- Requires lightweight domain ownership verification (HTML meta tag, verification file, or DNS TXT) before active probing, browser capture, or activation. Static analysis of public pages works before verification. The Docker image includes Chromium; Python installs use `pip install playwright && playwright install chromium` and automatically fall back to static + JS bundle discovery when a browser is unavailable.
- Optional scheduled re-scans keep the catalog current and produce reviewable new/changed/removed diffs.

See [docs/DISCOVERY.md](docs/DISCOVERY.md) for the full workflow, API endpoints and safety rules.

### Try the demo in 10 seconds

```bash
apimon demo
```

Opens a local workspace at `http://127.0.0.1:8090` with auto-login, a seeded fictional e-commerce API (4 services, 60 endpoints, 30 days of history, incidents and deliveries), and live simulated traffic. Demo data stays in `~/.apimon/demo` and never touches production data.

### Docker

```bash
docker compose up --build
```

Then open `http://localhost:8000`. Data persists in the `apimon_data` volume. For PostgreSQL:

```bash
docker compose -f docker-compose.yml -f docker-compose.postgres.yml up --build
```

The image builds the dashboard in a Node stage, installs only Python at runtime, and ships Playwright Chromium so URL discovery's deep browser scan works out of the box.

## Features

- **URL-first API discovery** — enter only a website URL to discover APIs from OpenAPI/Swagger specs, sitemap/robots, page links and forms, static JavaScript bundles (`fetch`/`axios`/XHR/templates), and an optional sandboxed Chromium pass; template clustering, evidence and confidence scoring, safe GET/HEAD baseline probes with JSON shape fingerprints and soft-404 detection, ownership verification, diffed re-scans, and one-click activation.
- **Static API discovery (repository)** — OpenAPI/Swagger 2/3, Postman, GraphQL SDL, `.http`, API Blueprint, plus extractors for Express, Fastify, Koa, NestJS, Hapi, Next.js, FastAPI, Flask, Django/DRF, Starlette, Laravel, Symfony, Slim, Spring Boot, Gin, Echo, Chi, Fiber, net/http, Rails, Sinatra, ASP.NET Core, Actix, and Axum, with generic and optional LLM fallback. Repository code is **never executed**. Re-scans produce reviewable diffs.
- **Active monitoring** — async `httpx` checks with DNS/connect/TLS/TTFB/transfer timing breakdowns, assertions, TLS expiry, latency thresholds, expected statuses, SSRF IP-pinning guard, global/per-host concurrency limits, jitter, restart catch-up, and safe defaults (GET/HEAD auto only; write methods paused until acknowledged).
- **Real-traffic monitoring** — Python (FastAPI/Flask/Django), Node.js (Express/Fastify/NestJS), plain PHP (single-file drop-in, no Composer), and Laravel SDKs with bounded queues, batched gzip ingest, idempotent batches, route-pattern normalization, redaction, sampling, and silent failure.
- **Incidents & alerts** — N-consecutive-failure state machine, M-success recovery, latency degradation, service-outage grouping, dedup/cooldown, quiet hours, mute, escalation, maintenance windows, SMTP email (HTML + plain text), and HMAC-signed webhooks with retries and delivery history.
- **Analytics** — raw request history, 1m/1h/1d rollups with mergeable histograms, accurate percentiles, uptime, Apdex-style score, anomaly hints, SLA reports exported as CSV/PDF, and scheduled report configuration.
- **Dashboard** — onboarding, overview with KPIs/charts/90-day uptime strip/live activity, endpoints table & tree views with saved views and scan review, endpoint detail tabs (history waterfall, configuration, assertions, incidents, rules, source), incidents, real traffic, alerts, maintenance, reports, settings, command palette (⌘K/Ctrl+K), SSE live updates, dark/light/system themes with no flash, and every loading/empty/error state.
- **Public status page** — optional per-project status page with 90-day uptime bars and incident history.
- **Licensing & white-label** — offline Ed25519 license keys, Starter/Pro/Business tiers, 14-day trial, usage bars, custom name/logo/favicon/accent colors, and gated “Powered by” removal.

## Screens and workflows

| Area | What you can do |
|---|---|
| Overview | Health banner, uptime/latency/traffic/error KPIs with deltas and sparklines, response-time and status charts, slowest/failing endpoints, recent incidents, 90-day uptime, live check stream |
| Endpoints | Search/filter/sort, table & tree views, saved views, bulk pause/resume/interval/delete, add manually, rescan with approve/reject diff review |
| Discovery | URL scan with live progress, ownership verification, review table with source/confidence/evidence badges, baseline results, new/changed/removed filters, evidence expansion, one-click monitor, scheduled re-scans, run history |
| Endpoint detail | Run check now, pause/resume with write-safety confirmation, latency/volume charts, full request history with timing waterfall & sanitized headers, config editor, body assertions, incidents, rules, discovery source |
| Incidents | Filterable list, MTTR/frequency summary, detail timeline, notes, acknowledge/resolve/mute, share link, incident-window chart |
| Real Traffic | Live request volume, route leaderboards, coverage gaps (traffic without checks / checks without traffic), SDK connection status, copy-paste snippets with one-time SDK keys |
| Alerts | Sentence-style rule builder, SMTP/webhook channel setup with test buttons, delivery history with retries, quiet hours/cooldown/escalation |
| Maintenance | Scheduled/recurring windows with scope preview, alert suppression, uptime exclusion |
| Reports | Uptime/SLA summary, per-endpoint table, CSV/PDF export, scheduled digest settings |
| Settings | Project/auth/webhook, team & roles, password/2FA/sessions, API keys, branding, license, backup, audit log, about |

## Documentation

- [Configuration reference](docs/CONFIGURATION.md)
- [URL discovery guide](docs/DISCOVERY.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Product & technical decisions](docs/DECISIONS.md)
- [Scanner support matrix](docs/SCANNER.md)
- [Real-traffic SDK guides](docs/SDKS.md)
- [Security guide](docs/SECURITY.md)
- [Upgrade guide](docs/UPGRADING.md)
- [Troubleshooting FAQ](docs/TROUBLESHOOTING.md)
- [Commercial license](docs/COMMERCIAL_LICENSE.md)
- [Release checklist](docs/RELEASE_CHECKLIST.md)
- [Private license generator](tools/license-gen/README.md)
- [Master specification](docs/product-brief.md)

## CLI

```text
apimon init <source>        Scan a GitHub URL, local folder, or ZIP and create a project
apimon scan [project]       Re-scan and review pending catalog diffs
apimon start                Run the server, scheduler, and alert worker
apimon demo                 Launch the local demo workspace
apimon status               Show database counts and dashboard URL
apimon doctor               Check Python, data directory, database, and port
apimon export [project]     Export the catalog as JSON or CSV (no secrets)
apimon backup               Consistent online SQLite backup
apimon license install KEY  Verify and install an offline license key
apimon version              Print the version
```

## Scheduled & background work

The embedded single-worker runtime starts the scheduler, retention job, alert delivery worker, URL discovery runner and scheduled re-scan worker. Do not run multiple workers or replicas against the same database — the scheduler is owned by one process. PostgreSQL is supported as a database backend; scale vertically or run a single active scheduler replica.

## Development

```bash
pip install -e ".[dev]"
pytest                                          # backend, ingest, licensing, CLI, SDK tests
ruff check apimon tests sdks/python tools/license-gen
mypy apimon

cd frontend
npm ci
npm run typecheck
npm test -- --run
npm run build                                   # outputs into apimon/web

node --test sdks/node/test/sdk.test.js          # Node SDK tests (zero dependencies)

python scripts/build_frontend.py                # helper used by packaging/CI
python -m build                                 # wheel + sdist
```

### End-to-end tests (Playwright)

```bash
# Terminal 1
apimon demo --port 8091 --no-browser --reset --data-dir .e2e-demo

# Terminal 2
cd frontend
npx playwright install chromium
npx playwright test
```

## Repository layout

```text
apimon/                 Python package (API, discovery, scanner, monitor, incidents, alerts, ingest, demo, web)
frontend/               React + TypeScript + Vite dashboard source, unit tests, Playwright specs
sdks/python/            apimon-sdk (FastAPI/Flask/Django)
sdks/node/              @apimon/sdk (Express/Fastify/NestJS)
sdks/php/laravel/       apimon/laravel (Laravel middleware)
sdks/php/plain/         Plain PHP SDK guide (single-file apimon.php ships in apimon/sdk_assets/php)
tools/license-gen/      Private Ed25519 license generator (never shipped)
examples/               Sample apps that send real traffic to APIMon
alembic/                Schema migrations
tests/                  Backend, scanner, monitor, incident, alert, ingest, licensing, CLI and SDK tests
docs/                   Guides and commercial license
```

## License

Proprietary commercial software. See [docs/COMMERCIAL_LICENSE.md](docs/COMMERCIAL_LICENSE.md) and [LICENSE](LICENSE).
