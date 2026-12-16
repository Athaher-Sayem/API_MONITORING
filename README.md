# APIMon

**Give us your GitHub URL. We find your APIs, watch them 24/7, and tell you the moment they break.**

APIMon is a self-hosted, install-and-go API monitoring platform. It scans a GitHub
repository, discovers API endpoints statically, monitors them with scheduled checks
and real-traffic SDKs, and alerts your team by email and webhook.

## Quick start

```bash
pip install apimon
apimon init https://github.com/acme/orders-api
apimon start
```

Open the dashboard URL printed by `apimon start` and complete the first-run wizard.

### Try the demo

```bash
apimon demo
```

### Docker

```bash
docker compose up --build
```

## Features

- Static API discovery from OpenAPI/Swagger, Postman, GraphQL, `.http`, API Blueprint,
  and framework extractors for Python, Node.js, PHP, Java/Kotlin, Go, Ruby, C# and Rust.
- Active synthetic checks with timing breakdowns, assertions, TLS expiry, SSRF protection,
  and safe GET/HEAD defaults.
- Real-traffic ingest with Python, Node.js and Laravel SDKs.
- Incidents, grouped alerts, SMTP email, signed webhooks, cooldowns, quiet hours and
  maintenance windows.
- A premium dark/light dashboard, public status page, demo mode and white-label branding.
- Offline Ed25519 licensing with Starter, Pro and Business tiers.

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Decisions](docs/DECISIONS.md)
- [Configuration](docs/CONFIGURATION.md)
- [Scanner support matrix](docs/SCANNER.md)
- [Security](docs/SECURITY.md)
- [Upgrade guide](docs/UPGRADING.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Commercial license](docs/COMMERCIAL_LICENSE.md)
- [Master specification](apimon-master-prompt.md)

## Development

Backend tests: `pytest`
Frontend tests: `cd frontend && npm test`
Frontend build: `cd frontend && npm run build`
