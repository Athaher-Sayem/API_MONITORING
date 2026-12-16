# APIMon

**Give us your GitHub URL. We find your APIs, watch them 24/7, and tell you the moment they break.**

APIMon is a self-hosted, install-and-go API monitoring platform. It scans a repository statically, discovers and structures its API endpoints, monitors them with scheduled checks and real-traffic SDKs, and alerts your team by email and signed webhooks — all behind a premium dark/light dashboard you can white-label.

![APIMon overview dashboard](docs/screenshots/overview-dark.png)

<p align="center"><sub>Overview · <a href="docs/screenshots/endpoints-dark.png">Endpoints</a> · <a href="docs/screenshots/alerts-dark.png">Alerts</a> · <a href="docs/screenshots/overview-light.png">Light theme</a> — captured from the seeded demo workspace.</sub></p>

## Quick start

```bash
pip install apimon
apimon init https://github.com/acme/orders-api
apimon start
```

`apimon init` clones the repository shallowly, detects the stack, extracts endpoints from specs and source, builds the catalog, and prints a confidence summary. `apimon start` launches the API, embedded scheduler, and alert worker, then prints the dashboard URL.

On first visit, the onboarding wizard walks through connecting a repository, reviewing discovered endpoints, setting the running API's base URL and auth, and connecting email alerts.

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

The image builds the dashboard in a Node stage and runs only Python at runtime.

## Features

- **Static API discovery** — OpenAPI/Swagger 2/3, Postman, GraphQL SDL, `.http`, API Blueprint, plus extractors for Express, Fastify, Koa, NestJS, Hapi, Next.js, FastAPI, Flask, Django/DRF, Starlette, Laravel, Symfony, Slim, Spring Boot, Gin, Echo, Chi, Fiber, net/http, Rails, Sinatra, ASP.NET Core, Actix, and Axum, with generic and optional LLM fallback. Repository code is **never executed**. Re-scans produce reviewable diffs.
- **Active monitoring** — async `httpx` checks with DNS/connect/TLS/TTFB/transfer timing breakdowns, assertions, TLS expiry, latency thresholds, expected statuses, SSRF IP-pinning guard, global/per-host concurrency limits, jitter, restart catch-up, and safe defaults (GET/HEAD auto only; write methods paused until acknowledged).
- **Real-traffic monitoring** — Python (FastAPI/Flask/Django), Node.js (Express/Fastify/NestJS), and Laravel SDKs with bounded queues, batched gzip ingest, idempotent batches, route-pattern normalization, redaction, sampling, and silent failure.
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
| Endpoint detail | Run check now, pause/resume with write-safety confirmation, latency/volume charts, full request history with timing waterfall & sanitized headers, config editor, body assertions, incidents, rules, discovery source |
| Incidents | Filterable list, MTTR/frequency summary, detail timeline, notes, acknowledge/resolve/mute, share link, incident-window chart |
| Real Traffic | Live request volume, route leaderboards, coverage gaps (traffic without checks / checks without traffic), SDK connection status, copy-paste snippets with one-time SDK keys |
| Alerts | Sentence-style rule builder, SMTP/webhook channel setup with test buttons, delivery history with retries, quiet hours/cooldown/escalation |
| Maintenance | Scheduled/recurring windows with scope preview, alert suppression, uptime exclusion |
| Reports | Uptime/SLA summary, per-endpoint table, CSV/PDF export, scheduled digest settings |
| Settings | Project/auth/webhook, team & roles, password/2FA/sessions, API keys, branding, license, backup, audit log, about |

## Documentation

- [Configuration reference](docs/CONFIGURATION.md)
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
- [Master specification](apimon-master-prompt.md)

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

The embedded single-worker runtime starts the scheduler, retention job, alert delivery worker, and (in demo mode) a traffic simulator. Do not run multiple workers or replicas against the same database — the scheduler is owned by one process. PostgreSQL is supported as a database backend; scale vertically or run a single active scheduler replica.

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
apimon/                 Python package (API, scanner, monitor, incidents, alerts, ingest, demo, web)
frontend/               React + TypeScript + Vite dashboard source, unit tests, Playwright specs
sdks/python/            apimon-sdk (FastAPI/Flask/Django)
sdks/node/              @apimon/sdk (Express/Fastify/NestJS)
sdks/php/laravel/       apimon/laravel (Laravel middleware)
tools/license-gen/      Private Ed25519 license generator (never shipped)
examples/               Sample apps that send real traffic to APIMon
alembic/                Schema migrations
tests/                  Backend, scanner, monitor, incident, alert, ingest, licensing, CLI and SDK tests
docs/                   Guides and commercial license
```

## License

Proprietary commercial software. See [docs/COMMERCIAL_LICENSE.md](docs/COMMERCIAL_LICENSE.md) and [LICENSE](LICENSE).
