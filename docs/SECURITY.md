# Security Guide

APIMon is designed to be self-hosted and internet-adjacent, so it treats repositories, scanned URLs, webhooks, uploads, and SDK payloads as untrusted input.

## Reporting a vulnerability

Email the maintainer privately with reproduction steps, affected version, and impact. Do not open a public issue for unpatched vulnerabilities. We aim to acknowledge reports within 3 business days.

## Authentication and access control

- First-run setup creates the only initial Owner; there are no default credentials and setup locks after the first account.
- Passwords use Argon2id; minimum length is 10 characters with weak-password checks.
- Sessions are database-backed, revocable, `HttpOnly`, `SameSite=Lax`, and `Secure` when `APIMON_BASE_URL` starts with `https://`.
- Cookie-authenticated mutations require the `X-CSRF-Token` header returned by `/auth/me` and login/setup responses.
- Roles: Owner (everything, licenses, owners), Admin (projects, endpoints, alerts, maintenance, user management except owners), Viewer (read-only).
- Optional TOTP 2FA (RFC 6238, one-step window); TOTP secrets are encrypted at rest.
- Login attempts are rate-limited per IP+email (5 per 5 minutes); API keys and ingest batches have independent limits.
- Sensitive actions are recorded in the audit log with actor, IP, and timestamp.

## Secrets at rest

SMTP passwords, webhook HMAC secrets and custom headers, project auth credentials, GitHub tokens, endpoint headers, LLM keys, and installed license keys are encrypted with Fernet. The key comes from `APIMON_SECRET_KEY` or `<data-dir>/secret.key` (mode `0600`). API responses only return masked metadata (`password_configured`, `hmac_configured`, header names); SDK keys are shown once at creation and stored hashed. Logs pass through a redaction filter for bearer tokens, passwords, tokens, and API keys.

## Static repository scanning

Repository code is never executed, imported, installed, or built.

- GitHub URLs must be `https://github.com/owner/repo`; cloning is shallow (`--depth 1 --single-branch`), disables prompts, hooks, LFS smudge, submodule recursion, and local protocol helpers, and has a timeout.
- ZIP archives are validated for absolute paths, `..` traversal, symlinks, encryption, entry count, and uncompressed size before extraction.
- `.git`, dependency, virtualenv, build, and binary files are skipped; files over 512 KB and totals over 50 MB (5,000 files) are rejected.
- Temporary clones/uploads are deleted after scanning. ZIP uploads are capped at 25 MB.
- Optional LLM fallback is off by default, uses the user's own key, sends selected snippets only, validates strict JSON, never treats snippet text as instructions, and marks results low confidence.

## SSRF protection

The monitor and webhook sender share one SSRF guard:

- Only `http`/`https`; credentials in URLs are rejected.
- Hostnames are resolved, and **every** resolved address is checked against private, loopback, link-local, multicast, reserved, unspecified, and shared (CGNAT) ranges, including IPv4-mapped IPv6.
- Requests are pinned to the validated IP (`Host` header + TLS SNI preserved) to prevent DNS rebinding. Redirects (when enabled) are followed manually with per-hop validation; authorization/cookie headers are dropped on host change. Redirects are never followed for webhooks.
- CIDR allowlisting (`APIMON_SSRF_ALLOWLIST`) is required to monitor internal networks.
- Only `GET`/`HEAD` checks run automatically. Write methods are imported paused and need explicit safety acknowledgement before scheduling or manual runs.

## Webhooks and outbound delivery

- Webhook URLs pass through the SSRF guard.
- Payloads are signed with `X-APIMon-Signature: sha256=HMAC_SHA256(secret, timestamp + "." + raw_body)` and `X-APIMon-Timestamp`.
- Retries use bounded attempts and exponential backoff. Failed deliveries never expose secrets in logs or API responses.
- Alert deduplication, cooldowns, quiet hours, mute, escalation caps, and maintenance suppression reduce abuse/noise.

## Ingest and SDKs

- SDK keys are scoped `ingest:write`; public API keys are `api:read` and cannot ingest.
- Batches require idempotent `batch_id`; decompressed size is capped; routes with query strings/fragments are rejected and numeric/UUID segments are normalized to `{id}` to prevent cardinality attacks.
- Ingest raw content is not evaluated; SDK-captured headers/bodies are off by default and redacted client-side when enabled.
- SDKs swallow all internal errors and use bounded queues, so an APIMon outage cannot crash or block the host application.

## Branding uploads

- Custom logo/favicon uploads require the `white_label` license feature.
- Allowed types and size limits are enforced server-side (logo 512 KB PNG/JPEG/WebP/SVG; favicon 256 KB PNG/ICO/SVG).
- SVG content is sanitized (scripts, event handlers, `javascript:`, and `foreignObject` removed). Stored files get random names under the data directory; traversal is prevented.

## License enforcement

License keys are verified offline with Ed25519. The private signing key never ships in the wheel or Docker image. Tampered signatures fail verification. Limits block new resources with an upgrade message but never delete data or stop existing monitoring.

## Deployment checklist

- [ ] Put APIMon behind HTTPS and set `APIMON_BASE_URL=https://...`.
- [ ] Set an explicit `APIMON_SECRET_KEY` stored in a secret manager, and back it up.
- [ ] Set `APIMON_LICENSE_PUBLIC_KEY` for paid deployments.
- [ ] Bind to localhost or a private network; do not expose the demo workspace.
- [ ] Restrict dashboard access (VPN, SSO proxy, or firewall) and keep at least one active Owner with 2FA.
- [ ] Keep `APIMON_SSRF_ALLOWLIST` empty unless monitoring internal services is intentional.
- [ ] Back up the database and uploads regularly; backups contain encrypted secrets and monitoring history.
- [ ] Run `pip-audit` / `npm audit` and update dependencies on a regular cadence.
- [ ] Review the audit log and rotate API keys/webhook secrets after staff changes.

## Dependency and supply-chain hygiene

CI runs Ruff, mypy, pytest, Vitest, Playwright specs, Node SDK tests, wheel packaging checks, and a Docker build. Before releases, run `pip-audit` and `npm audit --omit=dev`, and verify no `license_private.key`, `.env`, or customer data is committed.
