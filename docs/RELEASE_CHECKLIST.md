# Release Checklist

Run this checklist before tagging any release.

## 1. Repository hygiene

- [ ] `git status` is clean on the release commit.
- [ ] No `.env`, `secret.key`, `license_private.key`, `*.license`, demo data, database dumps, or customer data are tracked.
- [ ] `docs/DECISIONS.md` reflects any deviation from the master specification.
- [ ] Version bumped in `pyproject.toml`, `apimon/__init__.py`, `apimon/core/config.py`, `sdks/python`, `sdks/node/package.json`, and `sdks/php/laravel/composer.json` as applicable.

## 2. Automated checks

- [ ] Backend: `ruff check apimon tests sdks/python tools/license-gen`
- [ ] Backend: `mypy apimon`
- [ ] Backend: `pytest` (all tests pass, including licensing, ingest, incident, alert, report, status, demo, CLI, SDK tests)
- [ ] Frontend: `cd frontend && npm run typecheck`
- [ ] Frontend: `npm test -- --run`
- [ ] Frontend: `npm run build`
- [ ] Node SDK: `node --test sdks/node/test/sdk.test.js`
- [ ] E2E (when browser is available): run `apimon demo --port 8091 --no-browser --reset --data-dir .e2e-demo`, then `cd frontend && npx playwright test`
- [ ] Dependency audit: `pip-audit` and `npm audit --omit=dev` reviewed; no unresolved critical/high issues.

## 3. Build artifacts

- [ ] `python scripts/build_frontend.py` copies the built dashboard into `apimon/web`.
- [ ] `python -m build` succeeds and `dist/apimon-<version>-py3-none-any.whl` is created.
- [ ] Wheel inspection: `apimon/web/index.html` is present; `tools/`, `sdks/`, tests, and private keys are absent.
- [ ] Clean-venv install of the wheel on a machine/container without Node: `apimon version`, `apimon doctor`, and `apimon start` work.
- [ ] Docker image builds: `docker build -t apimon:release .`; container starts, `/healthz` returns 200, dashboard loads, `/data` volume persists.
- [ ] `docker compose up --build` reaches a working dashboard; optional PostgreSQL compose stack starts and writes data.

## 4. Functional acceptance (master prompt Section 15)

- [ ] GitHub URL and **website URL** both produce a structured, editable API catalog without choosing a stack; URL discovery verifies ownership, never probes/activates writes, detects soft-404s, activates safe GET/HEAD endpoints in one click, diffs re-scans, and falls back clearly when Playwright is unavailable.
- [ ] Browser tests for discovery either run (Playwright/Chromium installed — CI installs the `webscan` extra) or are explicitly skipped with a clear reason.
- [ ] Active checks and real-traffic data both work and are visually distinguished.
- [ ] Response time percentiles, failures, status codes, and full request history are visible per endpoint.
- [ ] Email and signed webhook alerts are delivered, deduplicated, testable, and recorded in history.
- [ ] Dark, light, and system themes work everywhere with no flash on load.
- [ ] Every page has loading, empty, error (and relevant offline/offline-equivalent) states and is responsive.
- [ ] Demo mode (`apimon demo`), public status page, and white-label branding work.
- [ ] Offline license keys verify and gate Starter/Pro/Business limits; over-limit behavior never deletes data or stops existing monitoring.
- [ ] No secrets in logs/API responses; no scanned repository code is ever executed.
- [ ] A fresh clone (`python scripts/build_frontend.py`, `pip install .`) and `docker compose up` both produce a working product.
- [ ] README, configuration reference, security guide, upgrade guide, troubleshooting FAQ, SDK docs, commercial license, and CI/CD workflows are in place.

## 5. Tag and publish

- [ ] Tag `v<version>` and push the tag (triggers `.github/workflows/release.yml`).
- [ ] Verify GitHub Release assets, GHCR Docker image, `apimon-sdk` package, `@apimon/sdk`, and Packagist tag as configured.
- [ ] Verify secrets for publishing are stored only in GitHub Actions secrets, never in the repository.
- [ ] Announce with screenshots from the demo workspace.
