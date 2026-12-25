# STOWPOST (v2.0 FOUNDRY)

**Open-Source Self-Hostable Storage, Media Delivery & Web Hosting Infrastructure**

STOWPOST is a `GPL-3.0-only` platform for storing, processing, publishing, and delivering files, optimized images, streaming video, and static websites on infrastructure you own—with zero mandatory cloud dependencies, zero subscriptions, zero artificial limits, and optional Telegram archive integration.

## Key Capabilities (v2.0 FOUNDRY)

- **Local-First & Independently Operable Core:** Runs out of the box with SQLite (WAL + FTS5) and local atomic filesystem storage (Mode A), or scales via Docker Compose + PostgreSQL + Valkey + Caddy + S3/R2 (Mode B/C).
- **Unified Storage Pools & Deterministic Placement:** Combine storage providers into policy-driven pools (`PRIMARY`, `MEDIA`, `ARCHIVE`, `TEMP`, `RECOVERY`) with explainable placement scoring, synchronous multi-provider replication, tenant-scoped `content_blobs` SHA-256 deduplication, durability policies, and quota reconciliation.
- **Multi-Provider Storage Abstraction & Lifecycle:** Unified `StorageProvider` contract across Local Filesystem, S3-compatible object storage (AWS SigV4), and optional Telegram MTProto (`TDENC2` & `TDMP1` compatible), with storage classes (`HOT`, `WARM`, `COLD`, `TEMP`, `PRIVATE`, `BACKUP`), streaming provider migration, lifecycle dry-run previews, and confirmation-gated execution.
- **Object Storage, S3 Subset & WebDAV:** Versioned `/v1` REST API (OpenAPI 3.1), documented S3-compatible subset under `/s3`, authenticated WebDAV under `/dav`, RBAC, and scoped API keys.
- **Digital Asset Management & Operator Search:** Collections (static, smart, expiring shared links), object tags, saved searches, tenant duplicate finder, streaming ZIP batch export/move/tag/delete, and SQLite FTS5 search supporting operators (`type:`, `size:`, `modified:`, `tag:`, `provider:`, `mime:`, `class:`, `ext:`, `sha:`, `is:duplicate`, `is:shared`, `expires:`).
- **Media Engine 2.0:** Bounded on-demand image transformations and named presets (`/images/{id}` and `/i/{id}/thumbnail|w/{width}|preset/{name}`), progressive HTTP Range video streaming (`206`/`416`), and FFmpeg non-upscaling HLS transcoding (`360p`–`2160p`).
- **STOWPOST Sites:** Static site ZIP/directory deployment with zip-slip protection, immutable deployment versions, instant rollback, SPA fallback, and DNS TXT custom domain verification.
- **Automation Workflows, Open-Source Plugins & MCP Server:** Declarative YAML/JSON event workflows with SSRF IP-pinning & loop protection, permission-gated plugin SDK with included `reference_webhook` plugin, and a JSON-RPC 2.0 MCP server exposing 20 compact metadata/storage tools over stdio and `/v1/mcp`.
- **Portability & Diagnostics:** Full workspace metadata + SHA-256-verified blob tar/gzip export/import (`GET/POST /v1/portability/export`, `POST /v1/portability/import`), secret redaction, 3-tree Folder Sync, verified backups, and `stowpost doctor`.
- **Developer Tooling:** React 19 / TypeScript / TanStack Query operational console (`@stowpost/console`), `stowpost` CLI, Python SDK, and TypeScript/JS SDK (`@stowpost/sdk`).

## Quick Start (Local Mode A)

```bash
cd stowpost
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
npm --prefix apps/console install && npm --prefix apps/console run build
python -m server.api.main
```

Open `http://127.0.0.1:8080` to complete first-run administrator setup, or run `stowpost doctor` to inspect installation health.

## Docker Compose Deployment (Mode B)

```bash
cp .env.example .env
docker compose up -d --build
```

## License

Licensed under **GNU General Public License v3.0 only** (`GPL-3.0-only`). See [LICENSE](LICENSE) and [NOTICE](NOTICE).
