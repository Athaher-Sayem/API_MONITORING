# Scanner Support Matrix

APIMon performs **static-only** analysis. Repository code is never executed, imported, installed or built.

## Sources

| Source | Support |
|---|---|
| GitHub URL (`https://github.com/owner/repo`) | Shallow clone, optional branch/tag, optional encrypted PAT |
| Local folder | Supported via CLI |
| ZIP archive | Supported via CLI, API upload, with traversal/symlink/zip-bomb checks |

## Priority order

1. API specifications: OpenAPI/Swagger 2 & 3 (YAML/JSON), Postman collections, GraphQL SDL, `.http`/`.rest`, API Blueprint.
2. Framework extractors (static parsing): see table below.
3. Generic route-like fallback (low confidence).
4. Optional LLM fallback: off by default, user-supplied key, selected snippets only, strict JSON, always marked low confidence.

## Framework extractors

| Language | Frameworks |
|---|---|
| Node.js / TypeScript | Express, Fastify, Koa, NestJS, Hapi, Next.js API routes (`pages/api` and `app/api/**/route.ts`) |
| Python | FastAPI, Flask, Django, Django REST Framework, Starlette |
| PHP | Laravel, Symfony, Slim |
| Java / Kotlin | Spring Boot |
| Go | Gin, Echo, Chi, Fiber, `net/http` |
| Ruby | Rails, Sinatra |
| C# | ASP.NET Core controllers and minimal APIs |
| Rust | Actix, Axum (best effort) |

## Confidence and merging

- Spec-only endpoint: `high`.
- Spec + code agree: merged, `high`, with `source_origin = spec+code`.
- Framework extractor-only: `medium`.
- Generic fallback / LLM fallback: `low`.
- Re-scans produce pending `added`, `changed` and `removed` diffs. Nothing changes in the catalog until an admin approves the diff (initial scans apply immediately).

## Safety limits

- Shallow, single-branch clone with timeout and no submodule recursion.
- Ignored directories include `.git`, `node_modules`, `vendor`, virtualenvs, build outputs and caches.
- Binary files and files over 512 KB are skipped.
- Limits: 5,000 files, 50 MB scanned, 14 directory levels, ZIP entries and uncompressed ZIP size caps.
- ZIP entries with absolute paths, `..`, symlinks or encryption are rejected.
- Temporary clones and uploads are deleted after scanning.
