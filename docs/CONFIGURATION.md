# Configuration Reference

APIMon reads settings from environment variables (prefix `APIMON_`) and an optional `.env` file in the working directory. Most product settings are managed in the dashboard; the variables below control the server itself.

## Core server

| Variable | Default | Description |
|---|---|---|
| `APIMON_DATA_DIR` | `./data` | Directory for the SQLite database, encryption key file, uploads, branding assets, and temporary files. Use a persistent volume in Docker (`/data`). |
| `DATABASE_URL` | unset | Optional PostgreSQL URL, e.g. `postgresql+asyncpg://apimon:apimon@localhost:5432/apimon`. When unset, SQLite in WAL mode is used under `APIMON_DATA_DIR`. Install the `postgres` extra (`pip install ".[postgres]"`) or use the Docker image. |
| `APIMON_SECRET_KEY` | auto-generated | Fernet key used to encrypt secrets at rest. If omitted, APIMon generates `<data-dir>/secret.key` (permissions `0600`). Set explicitly in managed environments and back it up separately from the database. |
| `APIMON_HOST` | `127.0.0.1` | Bind address. Docker sets `0.0.0.0`. |
| `APIMON_PORT` | `8000` | HTTP port. |
| `APIMON_BASE_URL` | `http://127.0.0.1:8000` | Public URL used in emails, webhook payloads, SDK snippets, status pages, and secure-cookie decisions. Set this to your HTTPS URL in production. |
| `APIMON_LOG_LEVEL` | `INFO` | Logging level. Secrets are redacted from logs by a filter. |
| `APIMON_SESSION_TTL_HOURS` | `168` | Session cookie lifetime. |
| `APIMON_SESSION_COOKIE` | `apimon_session` | Session cookie name. |
| `APIMON_CORS_ORIGINS` | `[]` | JSON array of allowed browser origins. Leave empty for same-origin deployments. |
| `APIMON_ENABLE_BACKGROUND` | `true` | Runs the embedded scheduler, retention job, and alert delivery worker. Keep `true` in production. |
| `APIMON_DEMO_MODE` | `false` | Enables demo seeding and `/auth/demo-login`. Only used by `apimon demo` on localhost. |
| `APIMON_TEST_MODE` | `false` | Bypasses license limit enforcement for automated tests. Never enable in production. |
| `APIMON_TRIAL_DAYS` | `14` | Length of the unlicensed trial. |
| `APIMON_VERSION` | package version | Displayed in health endpoints. |

## Security and monitoring

| Variable | Default | Description |
|---|---|---|
| `APIMON_LICENSE_PUBLIC_KEY` | unset | Base64 raw Ed25519 public key (32 bytes) or PEM public key used to verify offline license keys. Without it, APIMon stays in trial mode. |
| `APIMON_SSRF_ALLOWLIST` | `[]` | JSON array of CIDR networks allowed for active checks and webhooks, e.g. `["10.0.0.0/8", "192.168.0.0/16"]`. Loopback, private, link-local, and metadata addresses are blocked by default. |
| `APIMON_MAX_INGEST_BODY_BYTES` | `5000000` | Maximum decompressed SDK batch size in bytes. |
| `APIMON_INGEST_RATE_LIMIT_PER_MINUTE` | `120000` | Maximum ingest batch requests per minute per project API key. |
| `APIMON_LLM_ENABLED_DEFAULT` | `false` | Optional LLM fallback default (also requires a user-supplied API key per scan request). |

## Example `.env`

```dotenv
APIMON_DATA_DIR=/var/lib/apimon
APIMON_BASE_URL=https://apimon.example.com
APIMON_HOST=127.0.0.1
APIMON_PORT=8000
APIMON_SECRET_KEY=<output of: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())">
APIMON_LICENSE_PUBLIC_KEY=<contents of license_public.key>
# DATABASE_URL=postgresql+asyncpg://apimon:strong-password@db:5432/apimon
# APIMON_SSRF_ALLOWLIST=["10.0.0.0/8"]
```

## Optional extras

APIMon's base install stays small. Install extras only where needed, from a clone of this repository:

| Extra | Install | Purpose |
|---|---|---|
| `postgres` | `pip install ".[postgres]"` | `asyncpg` driver for PostgreSQL. |
| `webscan` | `pip install ".[webscan]" && playwright install chromium` | Deep headless-browser capture for URL discovery. Without it, discovery automatically falls back to static + JS bundle analysis and reports a warning. The Docker image includes Chromium. |
| `dev` | `pip install -e ".[dev]"` | Test suite, Ruff, mypy. |

Discovery scan budgets and limits (`mode`, `probe`, `max_pages`, `max_scripts`, `max_probes`, `max_requests`, `max_browser_pages`) are per-run API request options rather than environment variables; defaults are defined in `apimon/discovery/models.py`.

## Product settings (dashboard)

- **Settings → General:** project name, repository URL, base URL, auth for active checks, GitHub push webhook URL/secret.
- **Discovery:** website URL, scan mode, scope verification and subdomain/schedule toggles, review diffs and apply endpoints. See [DISCOVERY.md](DISCOVERY.md).
- **Settings → Team / Security:** users and roles, password, TOTP 2FA, sessions, audit log.
- **Settings → API keys:** SDK ingest keys and read-only public API keys (shown once).
- **Settings → Notifications:** SMTP email and signed webhook channels, test buttons, alert rules, quiet hours, cooldown, escalation, delivery history (on the Alerts page).
- **Settings → Branding:** product name, accent colors, logo/favicon (white-label features require Pro/Business).
- **Settings → License:** offline license status, usage bars, key installation.
- **Settings → Backup:** SQLite online backup download.

## Scheduled retention

Defaults (capped by the active plan's retention limit): raw results 14 days, 1-minute rollups 30 days, hourly rollups 180 days, daily rollups 730 days. Stored under the `settings` table key `retention`. The retention job runs at startup and every six hours.

## CLI reference

| Command | Purpose |
|---|---|
| `apimon init <source>` | Create a project, scan a GitHub URL, local folder, or ZIP, and print a catalog summary. Supports `--name`, `--base-url`, `--branch`, `--token`, `--auth-type`, `--non-interactive`. |
| `apimon scan [project] [--url ...]` | Re-scan and show pending diffs. |
| `apimon start [--host --port --data-dir]` | Start the server, scheduler, and alert worker. Prints the dashboard URL. Derives `base_url` from `--host`/`--port` unless `APIMON_BASE_URL` is explicitly set (so SDK ingest snippets use the right port). |
| `apimon demo [--port 8090 --reset --no-browser]` | Launch an isolated seeded demo workspace with auto-login and simulated traffic. |
| `apimon status [--data-dir]` | Show database path, users, projects, endpoint counts, and dashboard URL. |
| `apimon doctor [--data-dir]` | Check Python version, writable data directory, database connectivity, and port availability. |
| `apimon backup [--output FILE]` | Consistent online SQLite backup. PostgreSQL users should use `pg_dump`. |
| `apimon export [project] [--format json\|csv] [--output FILE]` | Export the catalog without secrets. |
| `apimon license install <key>` | Verify and install a signed license offline. |
| `apimon version` | Print the version. |

## Reverse proxy

Run APIMon behind a TLS-terminating reverse proxy in production and forward `Host`, `X-Forwarded-Proto`, and client IP headers. Set `APIMON_BASE_URL=https://...` so session cookies are marked `Secure` and links use HTTPS. Restrict access to the admin dashboard; the public status page path (`/status/<project-id>`) is intentionally unauthenticated when enabled.
