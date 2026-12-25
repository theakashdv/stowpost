# Changelog

## 0.1.0 (2026-12-25)
- Initial STOWPOST modular monolith release (`server/api`, `server/gateway`, `server/workers`).
- Local filesystem atomic provider, AWS SigV4 S3-compatible provider, and optional Telegram MTProto connector (`TDENC2` v2 & `TDMP1` v1 compatible).
- Normalized SQLite WAL + FTS5 metadata schema (`migrations/001_initial.sql`).
- Versioned `/v1` REST API (OpenAPI 3.1), `/s3` compatible subset, `/dav` WebDAV, `/metrics` Prometheus exposition.
- Bounded image transformation pipeline (`/images/{id}`) and HTTP Range / FFmpeg HLS video streaming (`/videos/{id}`).
- STOWPOST Sites static ZIP deployment, immutable versioning, rollback, SPA fallback, and custom domain tokens.
- Temporary object TTL expiration + GC, 3-tree Folder Sync with mass-deletion guard, and verified backup/restore.
- React 19 / TypeScript / TanStack Query web console, `stowpost` CLI, Python SDK, and TypeScript SDK.
