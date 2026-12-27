> The original brief, kept as history. APIMon was never published on PyPI: the name `apimon` there belongs to a different project, so do not follow the install command below. See the [README](../README.md).

# MASTER PROMPT: APIMon, a Self-Hosted API Monitoring Platform

> Paste this whole file into your AI coding tool (Claude Code recommended) as the project brief.
> Product name is a placeholder: **APIMon**. Replace it everywhere via one config constant.

---

## 0. HOW YOU (THE BUILDING AI) MUST WORK

You are a senior staff engineer and product designer building a commercial, sellable product.

1. Read this entire brief before writing any code.
2. Build in the **phases listed in Section 14**. Finish a phase, run its tests, summarize what works, then continue. Do not skip ahead.
3. Do not ask me questions. Where the brief is silent, choose the most standard, secure, lightweight option and record the decision in `docs/DECISIONS.md`.
4. Prefer boring, proven libraries. Keep the install small and fast.
5. Every feature must have error handling, empty states, loading states and tests.
6. Never execute code from a scanned repository. Static analysis only.
7. Quality bar: this will be sold to paying customers. No placeholder UI, no lorem ipsum, no half-working buttons.

---

## 1. PRODUCT VISION

APIMon is a **self-hosted, install-and-go API monitoring platform**.

A developer runs one command and points it at a **GitHub repository URL**. APIMon reads the repository, figures out the tech stack, **discovers and structures every API endpoint**, then starts monitoring them automatically. A premium dashboard shows health, speed, errors, status codes, request history and incidents. Developers are alerted when something breaks.

**One-line pitch:** "Give us your GitHub URL. We find your APIs, watch them 24/7, and tell you the moment they break."

### Core capabilities (all required)

- Monitor API response time.
- Detect API failures.
- Track HTTP status codes.
- Keep request history.
- Alert developers when APIs fail.
- Auto-discover APIs from a GitHub repo, **regardless of tech stack**.
- Two monitoring modes: **Active checks** (scheduled synthetic requests) and **Real-traffic** (SDK/middleware inside the customer's app).
- Premium, professional, white-label-ready dashboard with **dark and light themes and a toggle**.
- Ship as an installable package, with a Docker image as an alternative.
- Sold as a **self-hosted, one-time-license** product.

---

## 2. LOCKED TECHNICAL DECISIONS (DO NOT CHANGE)

| Area | Decision |
|---|---|
| Language (backend) | Python 3.11+ |
| Web framework | FastAPI (async) |
| HTTP checks | `httpx` async client |
| Scheduler | APScheduler (async), or a small in-house asyncio scheduler if simpler and more reliable |
| Database | SQLite in WAL mode by default; PostgreSQL optional via a single `DATABASE_URL` setting |
| ORM and migrations | SQLAlchemy 2.x + Alembic |
| Validation and settings | Pydantic v2 + pydantic-settings |
| CLI | Typer |
| Repo scanning | `git` shallow clone + tree-sitter + framework-specific extractors + OpenAPI-first strategy + optional LLM fallback |
| Frontend | React + TypeScript + Vite, **prebuilt and bundled inside the Python package** and served by FastAPI as static files |
| UI libraries | Tailwind CSS, shadcn/ui (Radix), TanStack Query, React Router, Recharts (or ECharts), lucide-react icons |
| Real-time UI updates | Server-Sent Events (simpler than WebSockets) |
| Email alerts | SMTP (configurable in UI and env). Webhook alerts also included by default |
| SDKs (real traffic) | Python (FastAPI, Flask, Django), Node.js (Express, NestJS, Fastify), PHP (Laravel) |
| Distribution | `pip install apimon` (wheel includes the built frontend) + official Docker image + `docker-compose.yml` |
| Licensing | Signed license keys, verified offline |

The customer must never need Node.js installed to **run** APIMon. Node is only needed in our build pipeline.

---

## 3. USER EXPERIENCE: THE 60-SECOND FLOW

```
pip install apimon
apimon init https://github.com/acme/orders-api
apimon start
```

1. `apimon init` clones the repo (shallow), detects the stack, extracts endpoints, and writes the catalog to the database. It prints a clear summary: stack found, number of endpoints, confidence breakdown, anything it could not resolve.
2. It asks (interactive, with flags for non-interactive use) for the **base URL** of the running API (for example `https://api.acme.com`) and optional auth (bearer token, API key header, basic auth).
3. `apimon start` launches the server and scheduler and prints the dashboard URL.
4. First visit to the dashboard runs a short **onboarding wizard**: create admin account, review the discovered endpoints, set check interval, connect email alerts, done.
5. Optional: install an SDK in the customer's app for real-traffic data (the dashboard shows copy-paste snippets per language).

Also provide `apimon scan`, `apimon status`, `apimon doctor`, `apimon license install <key>`, `apimon export` and `apimon backup`.

---

## 4. ARCHITECTURE

Single deployable service with clearly separated modules:

```
apimon/
  cli/              Typer commands
  api/              FastAPI routers (REST + SSE + ingest)
  core/             config, security, logging, licensing, errors
  db/               models, migrations, repositories
  scanner/          repo cloning, stack detection, extractors, LLM fallback
  monitor/          scheduler, check runner, result processor, rollups, retention
  incidents/        state machine, incident lifecycle
  alerts/           rules engine, channels (email, webhook), templates, dedup
  ingest/           real-traffic batch ingestion, auth, sampling
  web/              built React app (static) + SPA fallback
  demo/             demo-mode data seeder
sdks/
  python/           apimon-sdk (PyPI)
  node/             @apimon/sdk (npm)
  php/              apimon/laravel (Packagist)
frontend/           React source (build output copied into apimon/web)
docs/               README, DECISIONS, ARCHITECTURE, SDK docs, license docs
tests/
```

Design rules: async everywhere; background work never blocks request handling; every external call has a timeout; every module is independently testable.

---

## 5. REPOSITORY SCANNER (THE "MAGIC" FEATURE)

### 5.1 Input
A GitHub URL (public, or private with a Personal Access Token stored encrypted). Also support a local folder path and a ZIP upload as fallbacks. Optional: branch or tag.

### 5.2 Safety rules (mandatory)
- Shallow clone only (`--depth 1`), with size and file-count limits and a clone timeout.
- **Never run, import, install or build anything from the repo.** Static reading only.
- Ignore `node_modules`, `vendor`, `venv`, `.git`, `dist`, `build`, binaries and files over a size limit.
- Sanitize paths against traversal. Delete temporary clones after scanning.

### 5.3 Detection strategy (in this priority order)
1. **API specs first (highest accuracy):** OpenAPI 2/3 (YAML/JSON), Swagger, Postman collections, GraphQL schemas, `.http` files, API Blueprint. If found, use them as the primary source.
2. **Framework extractors (static analysis):** detect the stack from manifests (`package.json`, `requirements.txt`, `pyproject.toml`, `composer.json`, `pom.xml`, `build.gradle`, `go.mod`, `Gemfile`, `*.csproj`) and then run the matching extractor:
   - Node: Express, Fastify, Koa, NestJS, Hapi, Next.js API routes
   - Python: FastAPI, Flask, Django and Django REST Framework, Starlette
   - PHP: Laravel, Symfony, Slim
   - Java and Kotlin: Spring Boot
   - Go: Gin, Echo, Chi, Fiber, `net/http`
   - Ruby: Rails, Sinatra
   - C#: ASP.NET Core
   - Rust: Actix, Axum (best effort)
3. **Generic fallback:** regex and tree-sitter heuristics for route-like patterns in any language.
4. **Optional LLM fallback:** for unknown stacks or low-confidence files only. The user supplies their own provider key. The LLM receives only the relevant file snippets, must return strict JSON, and results are always marked `confidence: low` and require review. This feature is off by default.

### 5.4 What to extract per endpoint
Method, full path (with prefixes, router mounts, versioning resolved), path/query/body parameters, auth requirement (best guess), source file and line number, framework, description from docstrings or comments, tags or grouping, and a **confidence score** (high / medium / low). Deduplicate across sources and merge (for example OpenAPI plus code agree = high).

### 5.5 Also read for context
README and `/docs` for base URL hints and health-check paths; `.env.example`, `docker-compose.yml` and config files for ports and service names; migrations, ORM models and schema files to record **which DB tables each endpoint likely touches** (metadata only, shown in the endpoint detail panel); CI files for deployment hints.

### 5.6 Output
A structured **API Catalog**: Services, then Groups (tags or path prefixes), then Endpoints. Everything is editable in the UI (rename, group, disable, change expected status, add missing endpoints manually). Support **re-scan** with a diff view (new, removed and changed endpoints) so the catalog stays in sync as the repo evolves. Optional GitHub webhook endpoint to trigger a re-scan on push.

---

## 6. MONITORING ENGINE

### 6.1 Active checks
- Per-endpoint configuration: method, URL, headers, query, body (templated), timeout, interval (30s, 1m, 5m, 15m, custom), expected status codes or ranges, optional body assertions (contains text, JSON path equals value), optional max-latency threshold, follow-redirects toggle, region label (for future multi-location).
- **Safety default:** only `GET` and `HEAD` run automatically. `POST/PUT/PATCH/DELETE` endpoints are imported as **paused** and require explicit opt-in with a clear warning about side effects. Support "check profiles" so write endpoints can use a safe test payload or a dedicated health endpoint.
- Capture per check: total time and breakdown (DNS, connect, TLS, TTFB, transfer), status code, response size, error type (timeout, DNS failure, connection refused, TLS error, invalid response, assertion failed), response headers (sanitized), truncated response body snippet on failure, and timestamp.
- Optional: **SSL certificate expiry** monitoring with warnings at 30, 14 and 7 days.
- Concurrency control with a global limit and per-host politeness limit. Jitter on schedules to avoid thundering herd. Missed-run catch-up logic.
- **SSRF protection:** block private, loopback and link-local ranges by default; allow-list override in settings for customers who monitor internal networks.

### 6.2 Real-traffic monitoring (SDK/middleware)
- Lightweight SDKs for Python, Node.js and Laravel capture per request: method, route **pattern** (not raw URL), status code, duration, request and response size, timestamp, optional error class and message.
- SDKs are **non-blocking**: in-memory queue, batched async sending, retry with backoff, hard cap on memory, never crash or slow the host app, and silent failure if APIMon is unreachable.
- Config: project API key, sampling rate, ignore-paths list, header and body capture **off by default**, and automatic redaction of sensitive fields (authorization, cookies, passwords, tokens, card numbers).
- Ingest endpoint: authenticated by project key, accepts compressed batches, validates and rate-limits, and writes into the same metrics tables, tagged `source = real_traffic`.
- The dashboard shows both sources side by side and lets the user filter by source. It highlights "endpoints with real traffic but no active check" and the reverse.

### 6.3 Data processing
- Raw results kept for a configurable period (default 14 days).
- **Rollups** at 1-minute, 1-hour and 1-day resolution: count, success count, error count, min, avg, p50, p90, p95, p99, max latency, and status-code class counts (2xx, 3xx, 4xx, 5xx, timeout, network error).
- Retention jobs prune raw data and old rollups. Retention periods are configurable and tied to license tier.
- Uptime percentage and a simple **Apdex-style score** per endpoint.
- Anomaly hint: flag when latency exceeds the endpoint's own rolling baseline by a configurable factor (simple statistics, no ML needed).

---

## 7. INCIDENTS AND ALERTING

### 7.1 Incident state machine
States per endpoint: `healthy`, `degraded`, `down`, `paused`.
- `down` after N consecutive failures (default 2). `degraded` when latency threshold is breached or error rate is above X% over a window.
- **Recovery** requires M consecutive successes (default 2).
- Each transition creates or updates an **Incident** with start time, end time, duration, failing endpoints, error types, a timeline of events, and affected status codes. Support manual acknowledge, resolve, add note and mute.
- Group simultaneous failures of many endpoints on one service into a single parent incident to prevent alert storms.

### 7.2 Alert rules
Configurable rules: endpoint is down, recovered, latency above threshold, error rate above threshold, 5xx spike, SSL expiring, no data received from SDK for X minutes. Scope by service, group or endpoint. Severity levels: info, warning, critical.

### 7.3 Channels (v1)
1. **Email (SMTP):** settings page with host, port, TLS mode, username, password (encrypted at rest), from address, and a **Send test email** button. Beautiful responsive HTML email templates (light styling, status color header, endpoint, status code, error, duration, time, "View in dashboard" button) plus a plain-text alternative.
2. **Webhook:** configurable URL, method, custom headers, JSON payload template, **HMAC signature header** for verification, retries with exponential backoff, and a delivery log with response codes.

The channel layer must be a clean plugin interface so Slack, Discord, Telegram, SMS and PagerDuty can be added in v2 without touching core code.

### 7.4 Alert hygiene
Deduplication, cooldown windows, escalation (re-notify if still down after X minutes), quiet hours, a maintenance-window scheduler (suppresses alerts and excludes time from uptime), and a full **alert history log** with delivery status.

---

## 8. DATA MODEL (ENTITIES, NOT CODE)

Users and roles, Projects (a project equals one monitored repo or API), Services, Groups, Endpoints, EndpointConfigs, CheckResults (raw), MetricRollups (1m, 1h, 1d), Incidents, IncidentEvents, AlertRules, AlertChannels, AlertDeliveries, MaintenanceWindows, ScanRuns, ScanDiffs, ApiKeys (for SDK ingest and the public API), Settings, AuditLog, LicenseState.
Use UUIDs or sortable IDs, UTC timestamps everywhere, proper indexes on (endpoint, time), and soft-delete where history matters. Provide Alembic migrations and a safe SQLite to PostgreSQL path.

---

## 9. REST API (INTERNAL AND PUBLIC)

Versioned under `/api/v1`. Auto-generated OpenAPI docs at `/api/docs`. Resources: auth, projects, scans, services, endpoints, checks and results, metrics (time-series queries with range and resolution), incidents, alert rules, channels and deliveries, maintenance windows, API keys, settings, license, users, export, and health. Also: `/ingest/v1/batch` for SDKs, an SSE stream for live updates, and `/healthz` plus `/readyz` for the monitor itself.
Pagination, filtering, sorting and consistent error format on all list endpoints.

---

## 10. SECURITY REQUIREMENTS

- Admin login with Argon2 or bcrypt hashing, secure session cookies or JWT with refresh, CSRF protection, login rate limiting, optional TOTP 2FA, and roles (Owner, Admin, Viewer).
- All secrets (SMTP password, GitHub token, endpoint auth credentials, LLM key) encrypted at rest (Fernet or similar) with a key from the environment or an auto-generated key file with strict permissions. Secrets are **never** returned by the API or written to logs.
- Strict input validation, SSRF guard (Section 6.1), safe repo handling (Section 5.2), security headers, CORS locked down by default.
- Audit log for sensitive actions.
- Secure by default: no default passwords. The first-run wizard forces account creation.

---

## 11. LICENSING (SELF-HOSTED, ONE-TIME)

- **Signed license keys** (Ed25519). The public key is embedded in the product; the private key stays only in a separate, private **license-generator tool** (build this as a small separate CLI in `tools/license-gen`, not shipped to customers).
- Key payload: customer name or email, plan, max projects, max endpoints, max SDK-connected apps, feature flags (for example white-label, API access, SSO), data-retention limit, issued date, and optional support/update expiry date. Verification works **fully offline**.
- Suggested tiers (configurable): **Starter** (1 project, 50 endpoints), **Pro** (5 projects, 500 endpoints, white-label), **Business** (unlimited, white-label, priority support).
- Unlicensed mode: a free **14-day trial** or a generous demo cap, with a clear but classy banner. Over-limit behavior: stop adding new endpoints and show a friendly upgrade message, but **never delete or stop monitoring existing data**.
- White-label support: customer logo, product name, accent color, and favicon, with the license controlling whether "Powered by" is removable.
- Be realistic: a determined user can bypass offline license checks in Python. Implement tamper-resistant checks in several places and keep a clear commercial license document, but do not degrade the product for honest customers.

---

## 12. DASHBOARD: FULL DESIGN SPECIFICATION

**Design goal:** it must look like a funded SaaS product (think Linear, Vercel, Datadog and Stripe Dashboard quality). Calm, dense where useful, spacious where it matters. Zero "admin template" feel.

### 12.1 Design principles
Clarity first, then data density, then delight. Status must be readable at a glance via color plus icon plus text (never color alone). Consistent 4/8px spacing grid. Subtle motion only. Everything responsive (desktop first, excellent on tablet, usable on mobile). WCAG AA contrast in both themes. Full keyboard navigation with a **Command Palette (Ctrl/Cmd+K)** for jumping to endpoints, incidents and settings.

### 12.2 Theme system (dark and light, with toggle)
- A theme toggle in the top bar with three options: **Light, Dark, System**. The choice is persisted and applied with no flash on load.
- All colors are CSS variables (design tokens) so white-label accent changes work instantly in both themes.

**Dark theme tokens (default)**
- Background `#0B0D12`, surface `#12151C`, elevated surface `#171B24`, border `#222836`, text `#E6E9F0`, muted text `#8B93A7`.
- Accent (primary) `#6366F1` (indigo) with a soft gradient to `#8B5CF6` for hero elements.

**Light theme tokens**
- Background `#F6F7F9`, surface `#FFFFFF`, elevated `#FFFFFF` with soft shadow, border `#E4E7EC`, text `#0F172A`, muted text `#64748B`.
- Same accent, adjusted for contrast.

**Semantic colors (both themes, tuned per theme)**
- Success `#22C55E`, Warning `#F59E0B`, Danger `#EF4444`, Info `#38BDF8`, Neutral `#64748B`.
- HTTP status classes: 2xx green, 3xx blue, 4xx amber, 5xx red, timeout/network purple or gray (consistent everywhere, including charts and tables).

**Typography:** Inter for UI, JetBrains Mono for paths, URLs, status codes and code. Tabular numbers for all metrics. Clear scale (12 / 13 / 14 / 16 / 20 / 28 / 36).
**Shape and depth:** 10-12px radius on cards, 8px on inputs and buttons, hairline borders, very soft shadows in light mode, subtle inner glow and border highlights in dark mode. Optional gentle glass effect on the top bar and modals.

### 12.3 Layout
- **Left sidebar** (collapsible): logo and product name (white-label aware), project switcher, navigation (Overview, Endpoints, Incidents, Real Traffic, Alerts, Maintenance, Reports, Settings), and at the bottom a license badge and user menu.
- **Top bar:** global search and command palette trigger, time-range picker (15m, 1h, 6h, 24h, 7d, 30d, custom), auto-refresh control with a live indicator dot, theme toggle, notifications bell with unread incident count, user avatar menu.
- **Content area:** max-width fluid grid, page header with title, description and primary action.

### 12.4 Pages (all must be fully designed and functional)

1. **Login, first-run setup and onboarding wizard.** A split-screen branded layout. The wizard has steps: Create admin, Connect repo (GitHub URL field with live validation and a scan-progress animation), Review discovered endpoints, Set base URL and auth, Configure email alerts, Finish with a celebratory but tasteful completion screen.

2. **Overview (home).**
   - Top row of KPI cards with sparklines: Overall uptime, Avg response time, p95 latency, Total requests, Error rate, Open incidents. Each shows delta versus the previous period.
   - A big **System Status banner** ("All systems operational", "Partial degradation", "Major outage") with color and icon.
   - Response-time chart (line/area with p50, p95, p99 toggles and an incident overlay), a requests-over-time stacked bar by status class, and a **status-code distribution donut**.
   - "Slowest endpoints" and "Most failing endpoints" ranked lists with inline bars.
   - Recent incidents feed and a live activity stream.
   - A **service health heatmap or uptime-bar strip** (90 segments per service, each hover-able) in the style of status pages.

3. **Endpoints (the API Catalog).**
   - Data table with search, filters (service, group, method, status, source, confidence), column picker, sorting, saved views, bulk actions (pause, resume, change interval, delete).
   - Columns: status dot, method badge (color-coded), path in mono font, service, last status code, avg latency, p95, uptime 24h and 30d, 24h sparkline, last checked, source badges (Active, Real Traffic), confidence badge.
   - Toggle between **Table view** and **Tree view** (Service, Group, Endpoint).
   - **Endpoint detail drawer or page:** header with status and quick actions (Run check now, Pause, Edit); tabs for Overview (charts), **Request History** (virtualized table of every check and real request: time, status code, duration with timing waterfall breakdown, error type, size; expandable row showing sanitized headers and the response snippet; filters and CSV export), Configuration, Assertions, Incidents, Alert rules, and Source (file path, line number, framework, related DB tables).
   - **Scan review panel:** after a scan, show new, changed and removed endpoints with approve, reject and edit controls.

4. **Incidents.** A list with status chips (Ongoing, Acknowledged, Resolved), severity, duration and affected endpoints. The incident detail view has a timeline (detected, notified, acknowledged, recovered), a latency and error chart with the incident window highlighted, a failing-checks table, notes and comments, and actions (acknowledge, resolve, mute, share link). An MTTR and incident-frequency summary sits at the top.

5. **Real Traffic.** Live requests-per-minute chart, top routes by volume, error and latency leaderboards by route, status-code breakdown, a slow-request log, an SDK connection status panel (connected apps, last seen, version, sampling), and install snippets in tabs (Python, Node.js, Laravel) with one-click copy and the project API key.

6. **Alerts.** Tabs for Rules, Channels, History. A rule builder with a clear sentence-style UI ("When [endpoint group] has [3] consecutive failures, notify [channel] as [critical]"). A channel setup form for Email and Webhook with a **Test** button and live result. A delivery history table with status and retry info.

7. **Maintenance.** A calendar or list for scheduled windows, with recurring-window support and a preview of which endpoints are affected.

8. **Reports.** Uptime and performance reports by period, an SLA summary, and PDF or CSV export. Optional scheduled email reports (weekly digest) using the same SMTP.

9. **Settings.** Sections for General, Repository and Scan settings, Monitoring defaults, Retention, Security (password, 2FA, sessions, API keys), Team and roles, Notifications and SMTP, **Branding and white-label** (logo upload, name, accent color picker with live preview), License (status, tier, limits with usage bars, install-key field), Backup and export, and About.

10. **Optional public status page** (toggle in settings): a clean, customer-facing page with current status, 90-day uptime bars per service, and recent incident history, in the same design language. This is a strong selling point.

### 12.5 Component library (build once, reuse everywhere)
Buttons (primary, secondary, ghost, destructive, icon), inputs, selects, multi-selects, switches, tabs, tooltips, popovers, dialogs, drawers, toasts, dropdown menus, data tables (virtualized, sticky headers), KPI cards, sparkline, charts (line, area, bar, donut, heatmap, uptime strip), badges (status, method, severity, confidence), code/mono blocks with copy, timeline, skeleton loaders, empty states with illustration and CTA, error states with retry, a command palette, and a date-range picker.

### 12.6 Motion and polish
Skeleton loading instead of spinners, 150-200ms ease transitions, number count-up on KPI load, a gentle pulse on the "live" indicator and on down-state dots, smooth chart transitions, and page-transition fades. Respect `prefers-reduced-motion`.

### 12.7 States that must exist everywhere
Loading, empty, error, offline (lost connection to server), no-permission, and over-license-limit.

### 12.8 Demo mode (important for selling)
A `apimon demo` command that launches with a rich, realistic seeded dataset (a fictional e-commerce API with ~60 endpoints, 30 days of history, a few past incidents, live-simulated traffic). It lets prospects experience the full dashboard in 10 seconds, and powers marketing screenshots.

---

## 13. QUALITY, TESTING AND DOCS

- Backend: unit tests for every extractor (with fixture repos for each supported framework), the check runner, rollups, the incident state machine and alert rules; integration tests for the API and ingest endpoint; a test SMTP server; load test for ingest (target: 1,000 req/s on modest hardware with SQLite batching).
- Frontend: component tests, and end-to-end tests (Playwright) for onboarding, scan review, endpoint detail and alert setup, in both themes.
- Static checks: type checking (mypy or pyright, TypeScript strict), linting and formatting, and a dependency vulnerability audit in CI.
- Performance targets: dashboard first load under 2s on localhost, endpoint table smooth with 5,000 rows, monitor overhead under 150MB RAM at 500 endpoints.
- Docs: a polished README with a GIF or screenshots, a quick start, a configuration reference, SDK guides for all three languages, a scanner support matrix, a security guide, an upgrade guide, a troubleshooting FAQ, and a commercial license document.
- CI/CD: build the frontend, bundle it into the wheel, run all tests, build and push the Docker image, and publish the three SDK packages.

---

## 14. BUILD PHASES (FOLLOW IN ORDER)

**Phase 1: Foundation.** Project skeleton, config, DB models and migrations, auth, the CLI shell, logging, and the health endpoints. *Done when:* `apimon start` serves a login page and the API docs.

**Phase 2: Scanner.** Clone, stack detection, OpenAPI ingestion, and extractors for Express, NestJS, FastAPI, Flask, Django REST, Laravel and Spring Boot first; then the remaining frameworks, the generic fallback and the optional LLM fallback. Catalog storage and the re-scan diff. *Done when:* fixture repos for each framework produce correct endpoint lists with confidence scores.

**Phase 3: Monitoring engine.** Scheduler, check runner with timing breakdown, result storage, rollups, retention, SSRF guard and the safety defaults. *Done when:* 500 endpoints can be monitored reliably with accurate metrics.

**Phase 4: Incidents and alerts.** State machine, rules engine, email (SMTP) and webhook channels, templates, dedup, cooldown, maintenance windows and the history log. *Done when:* a simulated outage triggers one clean alert and one recovery alert.

**Phase 5: Dashboard.** Design tokens and both themes, the component library, then all pages in Section 12.4 in this order: onboarding, Overview, Endpoints and detail, Incidents, Alerts, Settings, Real Traffic, Maintenance, Reports, status page. SSE live updates, the command palette and demo mode. *Done when:* every page matches the spec in both themes with all states present.

**Phase 6: Real-traffic SDKs and ingest.** The ingest endpoint, then the Python, Node.js and Laravel SDKs with non-blocking batching and redaction, plus install docs. *Done when:* a sample app per language shows live data in the dashboard.

**Phase 7: Licensing and white-label.** The license generator tool, offline verification, tier limits, trial mode, and branding settings. *Done when:* keys of each tier correctly gate limits and features.

**Phase 8: Packaging and hardening.** Wheel with bundled frontend, Docker image and compose file, a security review, performance tuning, docs, and a release checklist. *Done when:* a clean machine can run `pip install apimon` and reach a working dashboard in under 60 seconds.

---

## 15. FINAL ACCEPTANCE CHECKLIST

- [ ] Paste a GitHub URL and get a structured, editable API catalog without choosing the stack.
- [ ] Active checks and real-traffic data both work and are clearly distinguished.
- [ ] Response time (with percentiles), failures, status codes and full request history are visible per endpoint.
- [ ] Alerts are delivered by email and webhook, de-duplicated, with test buttons and history.
- [ ] Dark, light and system themes work everywhere with no flash on load.
- [ ] Every page has loading, empty and error states, and is responsive.
- [ ] Demo mode, public status page and white-label branding work.
- [ ] License keys verify offline and gate tiers correctly.
- [ ] No secrets in logs or API responses; no repo code is ever executed.
- [ ] `pip install apimon` and `docker compose up` both give a working product.
- [ ] Docs, tests and CI are in place.


