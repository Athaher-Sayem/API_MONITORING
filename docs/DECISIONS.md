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
