# STOWPOST

**Open-Source Self-Hostable Storage, Media Delivery & Web Hosting Infrastructure**

STOWPOST is a `GPL-3.0-only` platform for storing, processing, publishing, and delivering files, optimized images, streaming video, and static websites on infrastructure you own—with zero mandatory cloud dependencies, zero subscriptions, and optional Telegram integration.

## Key Capabilities

- **Local-First Core:** Runs out of the box with SQLite (WAL + FTS5) and local atomic filesystem storage (Profile A), or scales via Docker Compose + PostgreSQL + Valkey + Caddy + S3/R2 (Profile B/C).
- **Multi-Provider Storage Abstraction:** Unified `StorageProvider` contract across Local Filesystem, S3-compatible object storage (AWS SigV4), and optional Telegram MTProto (`TDENC2` & `TDMP1` compatible), with storage classes (`HOT`, `WARM`, `COLD`, `TEMP`, `PRIVATE`, `BACKUP`) and zero-ID-change migration.
- **Object Storage & S3/WebDAV Interfaces:** Versioned `/v1` REST API (with OpenAPI 3.1), documented S3-compatible subset under `/s3`, and authenticated WebDAV under `/dav`.
- **Media Pipelines:** Bounded on-demand image transformations (`/images/{id}?w=...&format=webp|avif`), progressive HTTP Range video streaming (`206`/`416`), and FFmpeg non-upscaling HLS transcoding (`360p`–`2160p`).
- **STOWPOST Sites:** Static site ZIP/directory deployment with zip-slip protection, immutable deployment versions, instant rollback, SPA fallback, and custom domain verification.
- **Temporary Storage & Backups:** Expiring TTL objects + garbage collection, 3-tree Folder Sync with mass-deletion protection, and verified tar/SQLite snapshot backup & restore.
- **Developer Tooling:** React/TypeScript web console, `stowpost` CLI, Python SDK, and TypeScript/JS SDK (`@stowpost/sdk`).

## Quick Start (Local Profile A)

```bash
cd stowpost
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
npm --prefix apps/console install && npm --prefix apps/console run build
python -m server.api.main
```

Open `http://127.0.0.1:8080` to complete first-run administrator setup.

## Docker Compose Deployment (Profile B)

```bash
cp .env.example .env
docker compose up -d --build
```

## License

Licensed under **GNU General Public License v3.0 only** (`GPL-3.0-only`). See [LICENSE](LICENSE) and [NOTICE](NOTICE).
