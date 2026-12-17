# URL-First API Discovery

APIMon can discover and monitor an API from **only a website URL** — no repository, token or specification file required.

```text
Website URL
  → scope + safety checks
  → passive discovery (robots, sitemap, OpenAPI/Swagger, HTML links/forms, JS bundles)
  → domain ownership verification
  → optional sandboxed headless-browser pass
  → URL-template clustering and dedupe
  → safe GET/HEAD baseline probes
  → confidence scoring and evidence
  → review diff → one-click monitor → scheduled re-scans
```

## What it finds

| Source | What APIMon reads | Notes |
|---|---|---|
| OpenAPI / Swagger | `/openapi.json`, `/openapi.yaml`, `/swagger.json`, `/api-docs`, `/v3/api-docs`, `/swagger/v1/swagger.json`, `/api/openapi.json`, `/spec/openapi.json`, `/docs/openapi.json`, `/.well-known/openapi.*` (plus equivalents under the start path) | Highest confidence (`high`); descriptions, parameters, auth hints and path templates are preserved. |
| Site structure | `robots.txt`, `/sitemap.xml`, `sitemap_index.xml`, bounded same-scope HTML pages | `Disallow` rules are respected; common login/logout/delete links and static assets are skipped. |
| HTML | `<a href="/api/...">` links, JSON links, `<form action method>` fields, inline `<script>` blocks | POST forms are catalogued but never submitted or probed. |
| JavaScript bundles | `<script src>`, modulepreloads and inline scripts parsed statically for `fetch(...)`, `axios.*(...)`, `axios({url, method})`, `*.get/post/put/patch/delete(...)`, `request(...)`/`apiRequest(...)`/`httpRequest(...)`, path literals and template literals such as `` `/api/v1/users/${id}/profile` `` → `/api/v1/users/{id}/profile` | No site JavaScript executes in static mode. Static assets and third-party URLs are filtered out. |
| Headless browser (optional) | Same-origin XHR/fetch responses and links rendered after client-side rendering, including query/body keys and observed status/content type | Chromium runs isolated with service workers blocked, downloads disabled, out-of-scope requests aborted, and every in-scope origin checked by the SSRF guard before navigation. |

Discovery never brute-forces paths, submits forms, calls `POST`/`PUT`/`PATCH`/`DELETE`, follows login flows, or catalogues third-party analytics/ads domains.

## Scope and domain verification

- The default scope is the exact host you enter, plus its `www` / bare variant. Subdomains can be enabled in **Discovery → Scope & continuous discovery** (`allow_subdomains`).
- **Passive analysis** (fetching public pages, specs and static JS bundles) works on an unverified scope so you can preview the API surface.
- **Active steps** — browser capture, safe GET/HEAD baseline probing, and activation of discovered endpoints — require lightweight ownership verification:
  1. Add `<meta name="apimon-verification" content="<token>">` to the homepage `<head>` (raw HTML, not client-rendered only), or
  2. Serve `<token>` as `text/plain` at `/.well-known/apimon-verification.txt`, or
  3. Add a DNS TXT record at `_apimon.<host>` with value `<token>` (requires the optional `dnspython` package in the server environment).
- `POST /api/v1/projects/{project_id}/discovery/verify-domain` checks all available methods and records `verified_at` / `verification_method`.
- After verifying a site that was first scanned while unverified, run the scan again to unlock browser capture and baseline probes.
- Test mode (`APIMON_TEST_MODE=true`) and demo mode auto-verify scopes for automated tests and the seeded demo workspace.

The token and instructions are available from `GET /api/v1/projects/{project_id}/discovery/settings`.

## Baselines, clustering and confidence

- Concrete observed URLs are grouped into templates: numeric IDs, UUIDs, dates and prefixed IDs become `{id}` / `{date}` (for example `/api/v1/orders/123` → `/api/v1/orders/{id}`), and concrete observations align to existing spec/JS templates (including named placeholders such as `{order_id}`).
- For GET/HEAD candidates, one safe probe is made with path placeholders replaced by `1` (configurable budget, 30 probes by default). Non-safe methods are never probed.
- Baseline output includes status code, content type, latency, expected status (learned from 2xx/3xx responses), auth-required hint (401/403), soft-404 flag, and a shallow JSON response-shape fingerprint (top-level and second-level field types, list item keys).
- Soft-404 detection catches single-page-app/catch-all fallbacks that answer unknown API paths with `200 text/html`, plus soft-404 reference pages matching a random nonexistent path.
- Confidence:
  - `high` — OpenAPI-sourced, browser-observed successful response (or multiple corroborating sources), JavaScript call verified by a successful probe, or several corroborating sources.
  - `medium` — JavaScript call, HTML form, probe-verified literal, browser-observed without strong status, or two sources.
  - `low` — single unverified literal/link, failed probe, or soft-404 suspect.
- Every candidate keeps evidence entries (source type, URL, snippet, line number, observed status/content type) and parameters (path/query/body).

## Review, activation and re-scans

- The **Discovery** page shows scan progress live, warnings, summary tiles, filters (All / New / Changed / Removed / In catalog), per-endpoint checkboxes, evidence expansion, baseline details and run history.
- Default selection is pending new/changed GET/HEAD endpoints that are not soft-404 suspects and do not need missing credentials. Write methods and removals are never selected by default, but can be ticked explicitly.
- Applying a selection:
  - **GET/HEAD** candidates activate immediately (`is_paused=false`, `next_run_at = now + 5s`) when the project has no missing auth requirement and the scope is verified. Learned expected status is applied.
  - **Auth-required** endpoints (OpenAPI security, browser/status 401/403) are catalogued but paused, counted as `needs_auth`, until project authentication is configured in the endpoint/project settings.
  - **Soft-404 suspects** stay paused.
  - **Write methods** are catalogued but always paused (`safety_acknowledged=false`); use the endpoint editor to explicitly acknowledge and enable them later. `activate_unsafe=true` on the apply request is an explicit API opt-in for acknowledged write activation and is never sent by the UI.
  - **Removed** candidates (only for endpoints originally created by URL discovery) soft-delete the endpoint and pause its check when approved.
  - Existing endpoints from repository scans are never overwritten or removed by URL discovery; matching candidates appear as `In catalog` (`unchanged`).
- Endpoint limit enforcement uses the existing license limits; duplicate applies never duplicate endpoints.
- Re-scans compare description, auth hints and parameters for `url_discovery` endpoints and produce `added` / `changed` / `removed` / `unchanged` candidates plus a preview baseline for each run. Only endpoints created by URL discovery are eligible for automatic removal candidates.

## Scheduled re-scans

When a verified scope has `schedule.enabled=true`, the in-process `DiscoveryScheduleWorker` (single server worker, no broker) checks every five minutes and starts a new discovery run when no run is active and the last completed run is older than the configured interval (1–168 hours, default 24). Each scheduled run appears in run history and produces the normal reviewable diff.

## API reference

All endpoints require a session (Viewer for GETs, Admin for mutations) and use the standard error envelope.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/discovery/url` | Start a run. Body: `{ "url": "https://site.com", "mode": "auto\|static\|browser", "probe": true, "max_pages": 8, "max_scripts": 20, "max_probes": 30, "max_requests": 160, "max_browser_pages": 5 }`. Returns `202` with the queued run. |
| `GET` | `/api/v1/projects/{project_id}/discovery/runs` | Run history (`page`, `page_size`). |
| `GET` | `/api/v1/projects/{project_id}/discovery/settings` | Scope, verification status/method, instructions for all three verification methods, schedule, browser availability. |
| `PUT` | `/api/v1/projects/{project_id}/discovery/settings` | Update `allow_subdomains`, `schedule_enabled`, `interval_hours`. |
| `POST` | `/api/v1/projects/{project_id}/discovery/verify-domain` | Attempt ownership verification. |
| `GET` | `/api/v1/discovery/runs/{run_id}` | Run detail with progress, stats, warnings, scope and candidates. |
| `GET` | `/api/v1/discovery/runs/{run_id}/candidates` | Flat candidate list (optional `change_type`, `approval_status` filters). |
| `POST` | `/api/v1/discovery/runs/{run_id}/cancel` | Cancel a queued/running run (`409` otherwise). |
| `POST` | `/api/v1/discovery/runs/{run_id}/apply` | Body: `{ "candidate_ids": ["uuid", ...], "activate": true, "activate_unsafe": false }`. Applies selection and returns counts plus updated run/items. |
| `POST` | `/api/v1/discovery/runs/{run_id}/reject` | Body: `{ "candidate_ids": ["uuid", ...] }` (or omit for all pending). Marks candidates ignored. |

SSE clients connected to `/api/v1/events` receive `discovery.progress`, `discovery.completed`, `discovery.failed`, `discovery.cancelled` and `discovery.applied` events carrying `project_id` and `run_id`.

Example flow with an existing session cookie and `X-CSRF-Token`:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/projects/$PROJECT/discovery/url \
  -H "Content-Type: application/json" -H "X-CSRF-Token: $CSRF" -b cookies.txt \
  -d '{"url":"https://example.com","mode":"auto"}'
# poll GET /api/v1/discovery/runs/$RUN until status == "completed"
curl -X POST http://127.0.0.1:8000/api/v1/discovery/runs/$RUN/apply \
  -H "Content-Type: application/json" -H "X-CSRF-Token: $CSRF" -b cookies.txt \
  -d '{"candidate_ids":["<candidate-uuid>"],"activate":true}'
```

## Browser installation and packaging

- **Docker:** the runtime image installs the `webscan` extra and Playwright Chromium (`PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`) with required system libraries, then runs as the non-root `apimon` user. Browser scanning works out of the box.
- **pip installs:** install the optional extra and browser:

  ```bash
  pip install "apimon[webscan]"
  playwright install chromium
  ```

- If Playwright or Chromium is unavailable, scans automatically fall back to static + JS bundle analysis and report a clear warning in the run notes. `mode=static` skips the browser explicitly; `mode=browser` still falls back with a warning when the browser cannot run.
- Deep scans are bounded: `max_pages`, `max_scripts`, `max_requests`, `max_probes`, `max_browser_pages`, plus a per-run browser time budget (40 seconds) and navigation timeout (15 seconds).

## Storage and migrations

Two tables were added in migration `d17c06fa0199`:

- `discovery_runs` — project, start/base URL, mode, status, stats/progress JSON, warnings, error, counts, timestamps.
- `discovery_candidates` — run/project, method, path, name/description, confidence, tags/parameters/evidence/baseline JSON, `change_type`, `existing_endpoint_id`, `approval_status`, timestamps.

Scope and schedule settings are stored per project in the `settings` table (`discovery_scope:<project_id>`, `discovery_schedule:<project_id>`). Scope verification tokens are per project.
