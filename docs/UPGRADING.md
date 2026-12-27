# Upgrade Guide

APIMon releases follow semantic versioning (`MAJOR.MINOR.PATCH`). Licenses issued for 1.x remain valid for 1.x releases; support/update expiry is shown in **Settings → License**.

## Before upgrading

1. Read the release notes for breaking changes and new migrations.
2. Create a backup:
   - CLI: `apimon backup --data-dir <path> --output pre-upgrade.db`
   - Dashboard: **Settings → Backup → Download backup** (SQLite).
   - PostgreSQL: `pg_dump -Fc -d apimon > pre-upgrade.dump`.
3. Copy `<data-dir>/secret.key` (or your `APIMON_SECRET_KEY`) somewhere safe. Without it, encrypted secrets in the database cannot be decrypted.
4. Export your catalog if you want a portable copy: `apimon export --format json`.

## Python installs

From your clone of this repository:

```bash
git pull
python scripts/build_frontend.py
pip install --upgrade .
apimon doctor
apimon start
```

The first step builds the matching dashboard and needs Node.js 22. A wheel attached to a GitHub release already contains it. Restarting replaces static assets. **Do not run multiple server workers** against the same database — the scheduler is embedded in the single worker.

## Docker

```bash
git pull
docker compose up --build -d
docker compose logs -f apimon
```

The `/data` volume (SQLite database, secret key, branding uploads) persists across image upgrades. Tagged images are published as `ghcr.io/<owner>/api_monitoring:<version>`.

## Database schema changes

APIMon uses SQLAlchemy 2 with Alembic revisions in `alembic/versions/`:

- **Fresh installs** create the current schema automatically at startup.
- **PostgreSQL** deployments should run migrations from a source checkout before starting a new version:
  ```bash
  DATABASE_URL=postgresql+asyncpg://... alembic upgrade head
  ```
- **Existing SQLite databases created before Alembic tracking was enabled** (v1.0.0 initial auto-created schema) do not have an `alembic_version` row. For 1.x patch releases that add no schema changes, simply upgrade. If a release note calls out a schema migration for SQLite:
  1. back up the database,
  2. restore the backup or use the release's documented SQL migration snippet, or
  3. export the catalog, start a fresh data directory, and re-import/re-scan.

The v1.0.0 schema is represented by revisions `c9be3f0467eb` → `d949319b0efc` → `da4bde7fcfe1` → `eb741a22d7c1`.

## SQLite → PostgreSQL

1. Stop APIMon.
2. Back up and export the catalog: `apimon backup` and `apimon export --format json`.
3. Provision PostgreSQL and set `DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/apimon`.
4. Install the PostgreSQL driver: `pip install asyncpg` (already included in the Docker image).
5. From a source checkout, run `alembic upgrade head` against the PostgreSQL URL.
6. Copy the same `APIMON_SECRET_KEY` (or `secret.key`) so encrypted secrets remain decryptable.
7. Start APIMon, sign in, and run a scan/import catalog; re-add alert channels or other config that is not part of the catalog export. For full data migration including raw history and rollups, use a SQL dump/data-migration tool of your choice (both backends use the same portable SQLAlchemy types).

## Rollback

1. Stop APIMon.
2. Restore the pre-upgrade database backup (and secret key if it changed).
3. Re-deploy the previous version. Schema changes are forward-compatible within 1.x patch releases; if a rollback spans a major schema migration, restore the backup rather than downgrading in place.

## SDK upgrades

- Python: `pip install --upgrade --force-reinstall "git+https://github.com/Athaher-Sayem/API_MONITORING.git#subdirectory=sdks/python"`
- Node.js: `git pull` in your clone, then `npm install <clone>/sdks/node` again
- Laravel: `git pull` in your clone, then `composer update apimon/laravel`

SDK configuration and wire format (`POST /ingest/v1/batch`) are backward compatible within 1.x. Always upgrade servers before SDKs when a release note says so.
