# Current Implementation Baseline (STOWPOST v1.0.0 → v2.0 Foundry)

**Baseline Commit:** `39e37f0` (`v1.0.0`)  
**Repository Path:** `c:\Users\theak\OneDrive\Desktop\Telegram-Storage\stowpost`  
**Host Verified Environment:** Windows 11 `AMD64`, Python `3.12.10` (`sqlite3 3.49.1`), Node `v26.15.0`, `ffmpeg.exe` & `ffprobe.exe` installed; `cargo`/`rustc` and `docker` absent on host.

## Implemented Architecture Summary
- **Backend (`server/api`, `server/gateway`, `server/workers`):** FastAPI modular monolith exposing 62 OpenAPI routes under `/v1/*`, an S3-compatible subset under `/s3/*`, authenticated WebDAV under `/dav/*`, public/signed media and site delivery under `/images/*`, `/videos/*`, `/s/*`, and `/sites/*`, plus Prometheus metrics at `/metrics`.
- **Metadata (`core/metadata/db.py`, `migrations/001_initial.sql`):** Single migration `001_initial.sql` with 27 normalized tables + `objects_fts` (`FTS5`) virtual table + `schema_migrations` SHA-256 ledger.
- **Storage (`core/storage/`, `providers/`):** `StorageProvider` contract implemented by `LocalStorageProvider` (atomic temp+fsync+replace, 64 KiB range streaming), `S3StorageProvider` (AWS SigV4 over `httpx`), and `TelegramStorageProvider` (2 GB limit, E.164 phone validation, `FLOOD_WAIT`, `TDENC2` v2 + `TDMP1` v1 compatibility).
- **Media (`core/media/`):** Bounded Pillow image transform + deterministic variant cache; FFprobe inspection + FFmpeg non-upscaling HLS (`360p`–`2160p`) + HTTP `206`/`416` byte-range streaming.
- **Sites, Sync, Lifecycle (`core/deployments/`, `core/synchronization/`, `core/lifecycle/`):** Zip-slip-safe static site ZIP deployment, immutable versions, instant rollback, SPA fallback; 3-tree Folder Sync with `>50%` mass-deletion guard; TTL temp GC; SQLite `backup()` + tar.gz archive + isolated SHA-256 restore verification.
- **Clients (`apps/console`, `apps/cli`, `packages/sdk-*`):** Built React 19 + TanStack Query console mounted at `/`, `stowpost` CLI, Python SDK (`stowpost_sdk`), and TypeScript SDK (`@stowpost/sdk`).

## Gaps Identified for STOWPOST v2.0 (FOUNDRY)
1. **No Storage Pools or Deterministic Placement Engine:** Buckets bind to a single `default_provider_id` without pool priority, free-capacity thresholds, cost/latency rules, or placement decision explanations.
2. **No Content-Addressed Deduplication / Trash Retention Policy / Quota Reconciliation:** Duplicate uploads store duplicate blobs; soft-deleted objects lack scheduled trash purge and quota reconciliation tooling.
3. **No Unified Digital Asset Management (DAM):** No collections, tags, colour labels, saved searches, smart folders, or batch rename/move/metadata operations.
4. **Basic Search Only:** `GET /v1/objects?q=` runs FTS5 prefix match on `object_key` only—no search operators (`type:`, `size:>`, `modified:`, `tag:`, `provider:`, `is:shared`, `expires:`).
5. **No Declarative Automation Workflows:** No event-driven `object.created` / `deployment.completed` rule engine.
6. **No MCP Server or Plugin Ecosystem:** No stdio/HTTP MCP server exposing STOWPOST tools to AI coding environments, and no plugin manifest/loader interface.
7. **No Installation Portability Export/Import Bundle:** Backups capture tar+SQLite, but there is no clean JSON-manifest portability export/import across STOWPOST instances.
8. **Limited `stowpost doctor` Diagnostics & Console v1 Density:** `doctor` only checks `/v1/health` and FFmpeg paths; Console v1 has 8 tabs instead of full pool, DAM, workflow, MCP/plugin, and inspector views.
