# Troubleshooting FAQ

**`apimon start` says the port is in use.**
Run `apimon doctor` to see port availability, or start on another port: `apimon start --port 8001`. For demo mode the default is `8090`.

**I upgraded and now see a database/schema error.**
Back up the database, then follow [UPGRADING.md](UPGRADING.md). PostgreSQL users should run `alembic upgrade head`. SQLite users on 1.x patch releases need no manual migration.

**I lost my encryption key.**
Encrypted secrets (SMTP passwords, webhook secrets, project auth, license key, endpoint headers) cannot be recovered. Restore `<data-dir>/secret.key` or `APIMON_SECRET_KEY` from backup. If unrecoverable, start a new data directory and re-enter those secrets.

**A GitHub scan fails with authentication errors.**
Confirm the URL format `https://github.com/owner/repo`, the branch exists, and the personal access token has read access to the repository (`repo` scope for private repos). Tokens are encrypted at rest and never logged. Large or non-GitHub hosts are rejected by design.

**The scan found no endpoints.**
Check the scan warnings in the review dialog. Specs (OpenAPI/Swagger/Postman/GraphQL/.http/API Blueprint) give the highest accuracy. Framework extractors cover the matrix in [SCANNER.md](SCANNER.md); add missing endpoints manually from **Endpoints → Add endpoint**.

**Active checks fail with `blocked_ssrf`.**
Private, loopback, link-local, and metadata addresses are blocked by default. For internal APIs, add their CIDR ranges to `APIMON_SSRF_ALLOWLIST` as a JSON array (e.g. `["10.0.0.0/8"]`) and restart. Redirects to blocked hosts are also rejected.

**A POST endpoint is not monitored.**
By design only GET/HEAD run automatically. Open the endpoint, enable active checks, and confirm the safety acknowledgement (or acknowledge a bulk resume). Use a dedicated test payload, check profile, or URL override to avoid side effects.

**No alerts were sent.**
Check, in order: the rule is enabled; at least one enabled channel exists (or the rule selects a specific channel); the incident is not muted; the window is not in quiet hours for non-critical alerts; maintenance is not suppressing alerts; and **Alerts → History** for delivery attempts and errors. SMTP credentials can be tested with **Channels → Test**.

**Webhook deliveries fail with 403/502 or `blocked_ssrf`.**
Webhook URLs use the same SSRF guard. Ensure the receiver is publicly reachable or its CIDR is allowlisted. Verify the HMAC using `sha256=HMAC_SHA256(secret, timestamp + "." + raw_body)`. Check retry backoff and response codes in Alerts → History.

**Real Traffic shows no data or no SDK connected.**
Real-traffic data does not come from URL discovery or active checks — it is sent by an SDK/middleware running inside your application. Check, in order: (1) on **Real Traffic**, click **Generate SDK key** (no key means no app can report); (2) install the matching snippet in the app that handles your API requests — Python/Node.js/Laravel, or the single-file **Plain PHP** SDK for regular PHP sites (e.g. `api/chat.php`); (3) confirm the app server can reach the ingest URL. `127.0.0.1`/`localhost` only works when the app runs on the same machine as APIMon — for a hosted site, expose APIMon on a public HTTPS URL, set `APIMON_BASE_URL`, and restart so the snippet updates. Test the endpoint from the app server with `curl -X POST <ingest-url> -H "X-API-Key: apm_sdk_..." -H "Content-Type: application/json" -d '{"batch_id":"test-00000001","client":{"app_name":"curl-test","language":"php"},"records":[]}'`; a `200` response means connectivity and key are correct. Finally check that the SDK queue isn't dropping records (`droppedCount` / `dropped_count`), and that routes aren't excluded by `ignore_paths`. For React Native/proxies, ensure gzip is preserved or send identity encoding.

**URL discovery finds fewer APIs than expected (or no browser pass).**
Check the run notes on **Discovery**. Common causes: (1) the domain is not verified yet — add the meta tag, verification file or DNS TXT and verify, then run a new scan to unlock browser capture and GET/HEAD baseline probes; (2) Playwright/Chromium is missing — install with `pip install "apimon[webscan]" && playwright install chromium` (the Docker image already includes it) or use `mode=static`; (3) the site is a client-rendered SPA that only fetches APIs after login — static mode finds spec/JS references, while a verified `auto`/`browser` scan captures rendered network traffic; (4) the API is behind a login wall or hidden references — configure project auth or add real-traffic SDK data; hidden server-only routes that nobody references cannot be inferred from a public URL; (5) `robots.txt` disallows a path (respected by design) or the target is blocked by the SSRF guard.

**Domain verification fails.**
The meta tag must be present in the raw homepage HTML `<head>` (not only inserted by client-side JavaScript after load). The verification file must be `text/plain` at `/.well-known/apimon-verification.txt` on the exact origin. DNS TXT verification at `_apimon.<host>` needs `dnspython` installed in the server environment and may take a few minutes to propagate. Private/loopback targets need `APIMON_SSRF_ALLOWLIST`; test/demo mode auto-verifies. After verifying, re-run discovery so browser capture and baselines execute on the verified scope.

**A second project/endpoint/SDK app is blocked with HTTP 402 `license_limit_reached`.**
The active trial or plan limit was reached. Existing monitoring keeps running; install a higher-tier key under **Settings → License**. Business is unlimited (`-1`). White-label product name/logo/favicon/remove-Powered-by require Pro or Business.

**The license install fails.**
The server must have `APIMON_LICENSE_PUBLIC_KEY` matching the private key used by `tools/license-gen`. Check for missing/extra whitespace when pasting the key. Keys are verified offline; no network call is made.

**Dashboard shows “Reconnecting” and never “Live”.**
SSE (`/api/v1/events`) is blocked by a proxy buffering responses. Disable proxy buffering for `/api/v1/events` (the app sends `X-Accel-Buffering: no`), or rely on auto-refresh. The dashboard still works without SSE.

**How do I reset the admin password?**
Use another Owner/Admin account under Settings → Team, or restore a backup. There is intentionally no unauthenticated password reset. For a self-hosted emergency reset, stop APIMon and use a small Python script with the app's models to set a new Argon2 hash for the owner, then restart.

**Backup download says unsupported.**
Online backup download is SQLite-only. On PostgreSQL use `pg_dump -Fc -d apimon > backup.dump` and back up `secret.key` separately.

**Does `apimon demo` affect my real data?**
No. It uses `~/.apimon/demo` (or `--data-dir`) and a separate database, binds to `127.0.0.1`, and enables demo auto-login. Use `--reset` to rebuild the dataset. Never expose the demo server to the internet.

**How do I run the tests?**
```bash
pip install -e ".[dev]"
pytest
cd frontend && npm ci && npm run typecheck && npm test -- --run && npm run build
node --test sdks/node/test/sdk.test.js
```
For E2E tests: start `apimon demo --port 8091 --no-browser --reset --data-dir .e2e-demo`, then run `cd frontend && npx playwright install chromium && npx playwright test`.
