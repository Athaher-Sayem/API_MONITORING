# Architecture and Product Decisions

The master specification is `apimon-master-prompt.md`. Where it is silent, the
following defaults apply.

| # | Decision | Rationale |
|---|---|---|
| 1 | Repository is private and proprietary (`API_MONITORING`). | Commercial one-time-license product. |
| 2 | In-house asyncio scheduler backed by database due-times. | Fewer dependencies, reliable restart recovery, no broker. |
| 3 | One Uvicorn worker owns the embedded scheduler; ingest uses a bounded batch writer. | Keeps SQLite writes predictable and scheduler ownership unambiguous. |
| 4 | UUIDv4 primary keys, UTC timestamps, soft-delete for history-bearing entities. | Portable across SQLite and PostgreSQL. |
| 5 | Server-side DB sessions, Argon2id passwords, CSRF tokens, optional TOTP. | Simple, secure, revocable authentication without JWT storage issues. |
| 6 | Fernet encryption for secrets with env key or 0600 key file. | Boring, proven symmetric encryption. |
| 7 | Mergeable log-bucket latency histograms stored with rollups. | Percentiles stay accurate after raw results are pruned. |
| 8 | Self-hosted Inter and JetBrains Mono fonts. | Offline-first and no third-party requests. |
| 9 | ReportLab for PDF reports; CSV generated server-side. | Works at runtime without Node or system libraries. |
| 10 | 14-day trial at Starter limits. After expiry existing monitoring/data stay available, new additions are blocked with an upgrade banner. | Honest-customer friendly and matches the spec's never-delete/never-stop rule. |
| 11 | Extension tables: SavedView, SdkClient, IngestBatchReceipt, ReportSchedule. | Needed by saved views, SDK status, idempotent batch ingest and weekly reports. |
| 12 | Offline license checks use Ed25519 public key only; private key exists only in `tools/license-gen` use, never in shipped artifacts or git. | Protects signing key. |
| 13 | Scanner uses static spec parsers + regex/route heuristics; optional tree-sitter grammars are loaded lazily when installed. | Keeps install small and works on all Python versions while remaining static-only. |
| 14 | SSRF guard resolves hostnames and validates every redirect hop. | Prevents DNS rebinding and redirect bypasses. |
| 15 | Frontend build output is copied into `apimon/web` and packaged in the wheel. | Customers never need Node.js at runtime. |
| 16 | LLM fallback is off by default and only sends selected snippets with the user's own key and strict JSON validation. | Privacy and safety by default. |
| 17 | SSRF guard resolves hostnames, validates every resolved address against blocked ranges/allowlist, and pins the request to the validated IP while preserving the Host header and TLS SNI. Redirects are followed manually with per-hop validation and auth headers dropped on host change. | Prevents DNS rebinding and redirect-based SSRF bypasses. |
| 18 | Unresolved path placeholders (for example `{id}`) use `1` as the synthetic sample value unless a URL override is configured. | Lets discovered dynamic routes run without extra configuration; users can override per endpoint. |
| 19 | Check phase timings are derived from httpcore's async trace extension; TTFB covers request send through response headers, transfer covers response body. | Real timing breakdown while still using httpx. |
| 20 | The embedded scheduler claims due configs by advancing next_run_at in the database before dispatch, with jitter, global and per-host semaphores. After downtime each due endpoint runs once and reschedules from now. | Restart-safe scheduling without alert/check storms. |
| 21 | Scheduler work is embedded in the single server worker; running multiple workers against the same database is unsupported. | Avoids duplicate scheduling without an external broker. |
| 22 | Every new project gets default `down` (critical) and `recovered` (info) rules. A rule with an empty `channel_ids` list delivers to all enabled project channels. | New users get alerts as soon as they connect their first channel. |
| 23 | A failed check below the failure threshold marks the endpoint `degraded`; N consecutive failures (default 2) create a critical incident. A latency breach counts as degraded, resets the clean-success streak, and recovery needs M consecutive clean successes. | Clear at-a-glance status without noisy incidents. |
| 24 | Simultaneous critical failures on one service are grouped into a parent service incident once 3 endpoints fail within 120 seconds. Later failures join the parent without another down alert. | Prevents alert storms. |
| 25 | Quiet hours suppress info and warning alerts; critical alerts are still delivered. Incident mute suppresses all alerts for that incident. | Keeps on-call responsive for real outages. |
| 26 | Checks during a maintenance window are stored with `in_maintenance = true`, excluded from rollups/uptime, and skipped by the incident state machine and alert engine. | Uptime reflects only monitored, non-maintenance behaviour. |
| 27 | Webhooks sign `timestamp + "." + raw_body` with HMAC-SHA256 in `X-APIMon-Signature: sha256=...` and send `X-APIMon-Timestamp`. Webhook sends use the same SSRF IP-pinning guard and drop auth headers on host changes. | Verifiable, replay-aware delivery without SSRF exposure. |
| 28 | Deleting an alert channel disables it instead of removing the row so delivery history is preserved. Deleting a rule keeps historical deliveries with a null rule reference. | Auditability and delivery history. |
| 29 | Escalation re-notifies once per rule/channel for an ongoing critical incident after the configured number of minutes. | Meets the re-notify requirement without endless repeat paging. |
| 30 | Delivery retries use channel-configured `max_attempts` (default 3) and exponential backoff from `backoff_seconds` (default 30s), capped at one hour. | Bounded, predictable retries. |
| 31 | Dashboard pages are React routes served by FastAPI with prebuilt assets; the browser never needs Node. Recharts and Radix/cmdk power charts, dialogs, tabs and the command palette. | Matches the locked frontend stack. |
| 32 | Report exports are generated server-side: CSV directly and PDF with ReportLab. | Works without Node or system libraries at runtime. |
| 33 | Public status pages are per-project and disabled by default. The public endpoint exposes only project name, branding, service uptime bars, and incident titles/affected endpoint paths. | Safe sharing without exposing metrics, configs, or secrets. |
| 34 | Demo mode is enabled only via `apimon demo` (or `APIMON_DEMO_MODE=1`) and binds to localhost. It seeds a 60-endpoint workspace, auto-signs in through `/auth/demo-login`, and runs a synthetic traffic simulator instead of the real scheduler. | Prospects see the full dashboard in seconds without exposing demo auth in normal deployments. |
| 35 | New projects are seeded with default rules; scheduled report configuration is stored per project. | Onboarding and reporting need minimal setup. |
| 36 | Project API keys are stored as SHA-256 hashes with a display prefix. Raw keys are shown once at creation. SDK keys use `apm_sdk_` prefix and `ingest:write` scope; public API keys use `apm_pub_` and `api:read`. | Standard one-time secret disclosure. |
| 37 | Ingest normalizes route patterns (numeric/UUID segments become `{id}`, query strings rejected) and creates unknown routes as paused `real_traffic` catalog endpoints. Batch IDs are idempotent. | Keeps cardinality bounded and reveals routes without an active synthetic check. |
| 38 | Ingest uses bulk raw-result inserts and in-memory per-bucket aggregation before upserting rollups; SDKs use a bounded queue, background flush, gzip, and fail silently. | Meets high-volume ingestion without slowing host applications. |
| 39 | SDKs send an initial empty heartbeat batch so connected apps appear before their first request. | Accurate SDK connection status on the Real Traffic page. |
| 40 | Real-traffic failures (4xx/5xx/app errors) affect real-traffic metrics and rollups, not active-check incident state. SDK no-data rules notify when connected apps stop reporting. | Keeps synthetic health and observed behavior clearly separated. |
| 41 | License keys use the format `APIMON1.<base64url(payload JSON)>.<base64url(Ed25519 signature)>`; the server verifies with `APIMON_LICENSE_PUBLIC_KEY`. The private signing tool lives in `tools/license-gen` and is never packaged. | Offline verification with key custody outside the product. |
| 42 | Plans: Starter (1 project, 50 endpoints, 1 SDK app, 14-day retention), Pro (5, 500, 5, 90 days, white-label + API access), Business (unlimited, 365 days, all features). Keys may override limits/features. | Matches the brief's suggested tiers with configurable commercial terms. |
| 43 | Trial = 14 days at Starter limits. When trial expires or a license is invalid, new projects/endpoints/SDK apps/scans additions are blocked with a 402 upgrade error; existing data and monitoring stay untouched. | Honest-customer-safe enforcement. |
| 44 | White-label feature gates custom product name, logo/favicon upload and removing the “Powered by” badge. Accent colors are editable on every plan. If a white-label license lapses, display falls back to APIMon branding without deleting stored assets. | Prevents white-label use without the matching tier. |
| 45 | Uploaded SVG logos/favicons are sanitized (scripts, event handlers, foreignObject, javascript: removed); raster types and size limits are validated. | Prevents stored XSS via branding uploads. |
| 46 | Automated tests run with `test_mode=True`, which bypasses license limit enforcement so fixtures can be created freely; production defaults to `test_mode=False`. | Keeps the suite fast while licensing tests use real non-test settings. |
| 47 | The wheel/sdist use Hatchling with built frontend assets treated as build artifacts and copied into `apimon/web`; `tools/license-gen` and SDKs are excluded from the server wheel. | Customers only need `pip install apimon`; private signing code never ships. |
| 48 | Docker uses a multi-stage Node build + slim Python runtime (non-root, `/data` volume, healthcheck) and installs the `postgres` extra so the optional Compose PostgreSQL override works out of the box. | Small runtime image with no Node and working database choice. |
| 49 | Scheduled report digests are sent by a background worker (hourly check) through the project's first enabled email channel after each daily/weekly/monthly period; schedules without an email channel send nothing until one is configured. | Reuses the existing SMTP channel instead of duplicating configuration. |
| 50 | v1.0.0 fresh installs create the schema from SQLAlchemy metadata; Alembic revisions are maintained in `alembic/versions` for source/PostgreSQL migrations and future upgrades. Backups/exports are documented as the safe rollback path. | Simple fresh install while preserving a migration path. |
| 51 | When no branch is specified, projects store `default_branch = null` and clones use the remote repository's default branch (which may be `main` or `master`). GitHub push webhooks accept any branch until a monitored branch is configured. | Avoids failed clones/rescans on repositories whose default branch is not `main`. |
