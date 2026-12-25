# Changelog

## 2.0.0 — FOUNDRY (2026-12-25)
- **Additive Schema & Security Indexes:** Added `migrations/002_foundry_v2.sql` and `migrations/003_v2_security_indexes.sql` preserving byte-for-byte checksum compatibility with `migrations/001_initial.sql`.
- **v1 Remediation & Hardening:** Fixed IDORs, API scope checks (`require_scope` / `require_admin`), DNS TXT domain verification (`is_verified = 1`), streaming `SpooledTemporaryFile` migrations and tar/gzip backups, overwrite quota deltas, GC retry semantics, WebP fallback handling, cache-first image routing, and crash recovery for stalled worker jobs.
- **Unified Storage Pools & Durability:** Added `core/storage/pools.py` (`PlacementEngine`, multi-provider replication with compensation cleanup, tenant-scoped `content_blobs` deduplication, `durability_policies`, `reconcile_quota`) and `core/lifecycle/policies.py` (bucket lifecycle rules, dry-run preview, destructive confirmation gate).
- **Digital Asset Management & Search:** Added `core/dam/service.py` (collections, smart collections, expiring shared links without tenant leakage, tags, saved searches, duplicate detection, streaming ZIP batch export) and `core/search/service.py` (SQLite FTS5 + escaped `LIKE` and parameterized search operators).
- **Declarative Workflows, Plugins & MCP:** Added `core/automation/engine.py` (YAML/JSON workflows including YAML 1.1 `on:` parsing, DNS-rebinding-safe SSRF IP pinning, query-parameter redaction, cycle/idempotency guards), `plugins/loader.py` + `plugins/reference_webhook` (on-disk manifest ceiling + permission enforcement), and `server/mcp/server.py` (20 JSON-RPC 2.0 MCP tools over stdio and `/v1/mcp`).
- **Workspace Portability & CLI/SDKs:** Added `core/portability/exporter.py` (bounded, SHA-256-verified `.tar.gz` export/import with recursive secret stripping), `stowpost doctor` diagnostics, `stowpost search`, `stowpost pool`, `stowpost mcp`, and updated Python & JS/TS SDKs.
- **Console v2.0 (`@stowpost/console`):** Added Storage Pools, DAM & Search, Workflows & Plugins, MCP & Portability views, Command Palette, Object Inspector drawer, and `2.0.0` operational navigation.
- **Security Hardening Audit:** Remediated ECC security audit findings across scope enforcement, admin/manifest boundaries on plugins, shared backup directory isolation, SSRF DNS pinning, bounded archive decompression, FTS5 error handling, and replica/GC failure compensation.

## 0.1.0 / v1.0.0 (2026-12-25)
- Initial STOWPOST modular monolith release (`server/api`, `server/gateway`, `server/workers`).
- Local filesystem atomic provider, AWS SigV4 S3-compatible provider, and optional Telegram MTProto connector (`TDENC2` v2 & `TDMP1` v1 compatible).
- Normalized SQLite WAL + FTS5 metadata schema (`migrations/001_initial.sql`).
- Versioned `/v1` REST API (OpenAPI 3.1), `/s3` compatible subset, `/dav` WebDAV, `/metrics` Prometheus exposition.
- Bounded image transformation pipeline (`/images/{id}`) and HTTP Range / FFmpeg HLS video streaming (`/videos/{id}`).
- STOWPOST Sites static ZIP deployment, immutable versioning, rollback, SPA fallback, and custom domain tokens.
- Temporary object TTL expiration + GC, 3-tree Folder Sync with mass-deletion guard, and verified backup/restore.
- React 19 / TypeScript / TanStack Query web console, `stowpost` CLI, Python SDK, and TypeScript SDK.
