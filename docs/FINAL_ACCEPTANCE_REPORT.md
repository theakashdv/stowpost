# STOWPOST v2.0 (FOUNDRY) — Final Engineering & Acceptance Report

## 1. Feature Classification Matrix

| Feature | Implementation Status | Source Location | Test Status | Known Limitation | Remaining Work |
|---|---|---|---|---|---|
| Core Metadata DB & Migrations (`001`–`003`) | **IMPLEMENTED AND VERIFIED** | `core/metadata/db.py`, `migrations/001_initial.sql`, `002_foundry_v2.sql`, `003_v2_security_indexes.sql` | **PASS** | SQLite WAL + FTS5 tested live; PostgreSQL driver optional (`psycopg`) | Run live PostgreSQL CI integration suite |
| Auth, Sessions, RBAC, Scoped API Keys, SecretBox | **IMPLEMENTED AND VERIFIED** | `core/permissions/auth.py`, `server/api/deps.py`, `server/api/v1_routes.py`, `v2_*.py` | **PASS** | `require_scope` & `require_admin` enforced across v1 & v2 endpoints; MFA schema-ready | Add WebAuthn/TOTP MFA enrollment endpoints |
| Local Filesystem Provider & Dedup | **IMPLEMENTED AND VERIFIED** | `providers/local/provider.py`, `core/storage/service.py` | **PASS** | Tenant-scoped `content_blobs` deduplication (`workspace_id, provider_id, sha256`) | Optional multi-disk tiering daemon |
| Storage Pools, Deterministic Placement & Replication | **IMPLEMENTED AND VERIFIED** | `core/storage/pools.py`, `server/api/v2_storage_routes.py` | **PASS** | Synchronous replication with rollback/degraded compensation | Add background async replica healer worker |
| Lifecycle Policies, Dry-Run, Temp GC & Quota | **IMPLEMENTED AND VERIFIED** | `core/lifecycle/policies.py`, `core/lifecycle/gc.py` | **PASS** | Destructive expiration/purge requires `confirm_destructive=true`; preserves failed-delete tracking | Expose cron scheduler UI controls |
| Workspace Portability (Export & Verified Import) | **IMPLEMENTED AND VERIFIED** | `core/portability/exporter.py`, `server/api/v2_storage_routes.py` | **PASS** | Streams `.tar.gz` with recursive secret redaction, size caps, and per-blob SHA-256 verification | Add cross-engine SQLite-to-PostgreSQL CLI helper |
| S3-Compatible API Subset (`/s3/*`) | **IMPLEMENTED AND VERIFIED** | `server/api/s3_routes.py` | **PASS** | Subset only (ListV2, Put/Get/Head/Delete/Copy/Multipart) | Run boto3 / rclone / MinIO external interoperability CI |
| S3 External Storage Provider (`providers/s3`) | **IMPLEMENTED BUT UNVERIFIED** | `providers/s3/provider.py` | **NOT RUN** (no live MinIO/R2 in host env) | Requires live S3/MinIO endpoint | Run against live MinIO container in CI |
| WebDAV Server (`/dav/*`) | **IMPLEMENTED AND VERIFIED** | `server/api/webdav_routes.py` | **PASS** | Basic DAV level 1 (`OPTIONS`, `PROPFIND`, `GET`, `PUT`, `DELETE`, `MKCOL`) | Test desktop OS Finder/Explorer mounting |
| Optional Telegram Adapter + TDENC2/TDMP1 | **PARTIALLY IMPLEMENTED** | `providers/telegram/provider.py`, `providers/telegram/tdenc2.py` | **PASS** (TDENC2 vectors, TDMP1, E.164, FLOOD_WAIT); **NOT RUN** (live MTProto) | Interactive QR/OTP login not wired for live sessions | Connect authorized live Telethon session tests |
| Digital Asset Management & FTS5 Search | **IMPLEMENTED AND VERIFIED** | `core/dam/service.py`, `core/search/service.py`, `server/api/v2_platform_routes.py` | **PASS** | Collections, smart collections, expiring share links, tags, saved searches, duplicate finder, streaming ZIP batch export, FTS5 + operators | Add optional local OCR worker |
| Bounded Image Engine 2.0 (`/images/*`, `/i/*`) | **IMPLEMENTED AND VERIFIED** | `core/media/images.py`, `server/gateway/routes.py` | **PASS** | Cache-first lookup, named presets (`thumbnail`, `card`, `hero`), fixed WebP fallback | Add optional watermarking preset |
| Video Range Streaming & HLS (`/videos/*`) | **IMPLEMENTED AND VERIFIED** | `core/media/video.py`, `server/gateway/routes.py` | **PASS** (live FFmpeg MP4 + Range `206`/`416` + HLS + poster) | Software `libx264` CPU preset by default | Add VAAPI/NVENC hardware acceleration flags |
| Static Websites, Rollback & Domain DNS Verification | **IMPLEMENTED AND VERIFIED** | `core/deployments/sites.py`, `server/gateway/routes.py` | **PASS** | Requires `is_verified = 1` TXT token match; zip-slip guard + atomic versions | Add isolated Git repository build runner |
| Declarative Workflows & SSRF Protection | **IMPLEMENTED AND VERIFIED** | `core/automation/engine.py`, `server/api/v2_platform_routes.py` | **PASS** | Supports YAML/JSON `on:` syntax, DNS-pinned IP SSRF guard, cycle/idempotency checks | Add UI visual workflow builder tests |
| Plugin SDK & `reference_webhook` Plugin | **IMPLEMENTED AND VERIFIED** | `plugins/loader.py`, `plugins/reference_webhook/` | **PASS** | Admin-only registration/execution; on-disk `manifest.json` ceiling + scope intersection | Add sample image transform plugin |
| MCP Server (20 Tools, Stdio & `/v1/mcp`) | **IMPLEMENTED AND VERIFIED** | `server/mcp/server.py`, `server/api/v2_platform_routes.py` | **PASS** | Bounded metadata/reference JSON-RPC 2.0; all 20 tools scope-gated | Test live IDE integration with VS Code / Antigravity |
| Web Console (`@stowpost/console@2.0.0`) | **IMPLEMENTED AND VERIFIED (build)** | `apps/console/` | **PASS** (`tsc -b && vite build`, `382.26 kB`); **NOT RUN** (Playwright) | Multi-view operations UI + command palette + inspector built cleanly | Run Playwright Chromium/Firefox/WebKit + axe-core |
| CLI (`apps/cli`), `stowpost doctor`, Python & JS SDKs | **IMPLEMENTED AND VERIFIED** | `apps/cli/main.py`, `packages/sdk-python/`, `packages/sdk-js/` | **PASS** (CLI & Python SDK tested live; JS SDK not run separately) | Streaming uploads/downloads + deep health diagnostics | Run Vitest suite on `@stowpost/sdk` |
| Docker, Compose, Caddy, K8s | **IMPLEMENTED BUT UNVERIFIED** | `Dockerfile`, `compose.yaml`, `infrastructure/` | **BLOCKED** (`docker` CLI not installed on host) | Validated structurally by inspection only | Execute `docker compose up -d --build` on Docker host |
| Dynamic App Runtime (Section 12) | **NOT IMPLEMENTED** | N/A | **NOT RUN** | Intentionally deferred behind container isolation requirements | Implement isolated runtime executor |

---

## 2. Actual Test & Security Verification Summary

1. **STOWPOST Pytest Suite (`.venv\Scripts\python.exe -m pytest stowpost/tests -v --rootdir=stowpost -c stowpost/pyproject.toml`):** → **PASS (`11/11` passed, `0` failed in `18.91s`)**
   - Compatibility (`3` tests): `TDENC2` upstream envelope vectors, tamper rejection, `TDMP1` manifest & Telegram limits.
   - E2E & Integration (`5` v1 tests): 30-step workflow (live FFmpeg HLS + Range `206`/`416`, WebP/AVIF, temp TTL GC, Sites deploy/rollback, restart persistence, backup & SHA-256 isolated restore), CLI + Python SDK against live `uvicorn`, S3 subset/multipart/Tamil UTF-8 keys, WebDAV + streaming provider migration + zip-slip rejection, 3-tree Folder Sync + mass-deletion guard.
   - FOUNDRY v2.0 Integration (`3` tests): DAM tags/collections/shared collections/duplicates, FTS5 + operator search, batch ZIP export, declarative YAML workflow + SSRF loopback guard, `reference_webhook` permission gating, MCP JSON-RPC 2.0 20 tools, Storage Pools multi-provider placement + replication + tenant-scoped dedup, RBAC viewer/scope denial, verified DNS domain activation, lifecycle dry-run/confirmation, and SHA-256 workspace portability export/import.
2. **STOWPOST Console Build (`npm run build --prefix .\stowpost\apps\console`):** → **PASS** (`tsc -b && vite build`, `382.26 kB` bundle, `9.13 kB` CSS, exit code `0`).
3. **STOWPOST Local Benchmark (`benchmark_local.py`):** → **PASS** (`metadata_list_p50_ms: 8.46`, `metadata_list_p95_ms: 12.85`, `cached_image_p50_ms: 6.35`, `cached_image_p95_ms: 7.97` across `200` objects on Windows 11 AMD64, Python `3.12.10`).
4. **ECC Security Audits:** Two dedicated `ecc-security-auditor` passes (v1.0.0 baseline + v2.0 FOUNDRY modules); all reported CRITICAL/HIGH/MEDIUM/LOW findings were remediated prior to final test/build verification.
5. **Blocked / Not Run Externally:** Docker Compose (`docker` CLI absent), upstream Rust tests (`cargo`/`rustc` absent), live MinIO/R2, live Telegram MTProto, and Playwright browser matrix.

---

## 3. Release Readiness Checklist

- [x] `GPL-3.0-only` license & `NOTICE` upstream attribution preserved (`Telegram-Drive/` untouched)
- [x] ECC security audit remediations verified cleanly with `11/11` pytest PASS & console build PASS
- [x] Reproducible local benchmark & full acceptance evidence recorded
- [ ] Run `docker compose up -d --build` on a Docker host (Mode B/C verification)
- [ ] Run Playwright cross-browser + axe-core accessibility tests
