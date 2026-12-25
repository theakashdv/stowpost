# STOWPOST — Final Engineering & Acceptance Report

## 1. Feature Classification Matrix

| Feature | Implementation Status | Source Location | Test Status | Known Limitation | Remaining Work |
|---|---|---|---|---|---|
| Core Metadata DB & Migrations | **IMPLEMENTED AND VERIFIED** | `stowpost/core/metadata/db.py`, `stowpost/migrations/001_initial.sql` | **PASS** | SQLite tested live; PostgreSQL driver optional (`psycopg`) | Run live PostgreSQL integration suite |
| Auth, Sessions, RBAC, API Keys, SecretBox | **IMPLEMENTED AND VERIFIED** | `stowpost/core/permissions/auth.py` | **PASS** | Single-node session store; MFA/passkeys schema-ready | Add WebAuthn/TOTP MFA endpoints |
| Local Filesystem Provider | **IMPLEMENTED AND VERIFIED** | `stowpost/providers/local/provider.py` | **PASS** | Uses compact OS-safe `physical_key` (`<= 31` chars) | Optional Windows LongPaths / multi-disk tiering |
| Storage Abstraction, Buckets, Migration | **IMPLEMENTED AND VERIFIED** | `stowpost/core/storage/base.py`, `stowpost/core/storage/service.py` | **PASS** | Migration buffers via stream in `migrate_object_provider` | Stream-pipe large migrations without RAM buffer |
| S3-Compatible API Subset (`/s3/*`) | **IMPLEMENTED AND VERIFIED** | `stowpost/server/api/s3_routes.py` | **PASS** | Subset only (ListV2, Put/Get/Head/Delete/Copy/Multipart) | Add presigned S3 SigV4 URL validation & boto3 CI test |
| S3 External Storage Provider (`providers/s3`) | **IMPLEMENTED BUT UNVERIFIED** | `stowpost/providers/s3/provider.py` | **NOT RUN** (no live MinIO/R2 in host env) | Requires live S3/MinIO endpoint | Run against live MinIO container in CI |
| WebDAV Server (`/dav/*`) | **IMPLEMENTED AND VERIFIED** | `stowpost/server/api/webdav_routes.py` | **PASS** | Basic DAV level 1 (`OPTIONS`, `PROPFIND`, `GET`, `PUT`, `DELETE`, `MKCOL`) | Test Windows File Explorer & macOS Finder mounting |
| Optional Telegram Adapter + TDENC2/TDMP1 | **PARTIALLY IMPLEMENTED** | `stowpost/providers/telegram/provider.py`, `stowpost/providers/telegram/tdenc2.py` | **PASS** (TDENC2 vectors, TDMP1, E.164, FLOOD_WAIT); **NOT RUN** (live MTProto) | Live Telethon session loop not wired for interactive QR/OTP in server | Wire interactive Telethon session manager & test on authorized account |
| Bounded Image Delivery (`/images/*`) | **IMPLEMENTED AND VERIFIED** | `stowpost/core/media/images.py`, `stowpost/server/gateway/routes.py` | **PASS** | HEIC relies on FFmpeg fallback; watermarking not implemented | Add optional watermarking & libvips acceleration |
| Video Range Streaming & HLS (`/videos/*`) | **IMPLEMENTED AND VERIFIED** | `stowpost/core/media/video.py`, `stowpost/server/gateway/routes.py` | **PASS** (live FFmpeg MP4 + Range `206`/`416` + HLS + poster) | Software `libx264` CPU preset by default | Add VAAPI/NVENC hardware acceleration flags |
| Temporary Storage & Lifecycle GC | **IMPLEMENTED AND VERIFIED** | `stowpost/core/lifecycle/gc.py`, `stowpost/server/api/v1_routes.py` | **PASS** | Startup + periodic GC | Add bucket prefix `lifecycle_rules` evaluator |
| Static Website Hosting & Rollback | **IMPLEMENTED AND VERIFIED** | `stowpost/core/deployments/sites.py`, `stowpost/server/gateway/routes.py` | **PASS** | ZIP/CLI directory deploy implemented; Git webhook clone not implemented | Add isolated Git build runner & live DNS TXT check |
| 3-Tree Folder Sync Engine | **IMPLEMENTED AND VERIFIED** | `stowpost/core/synchronization/engine.py` | **PASS** | Manual/API trigger; no OS filesystem watcher daemon yet | Add `watchdog` continuous watcher + conflict file download helper |
| Backup & Isolated Restore Verification | **IMPLEMENTED AND VERIFIED** | `stowpost/core/lifecycle/backup.py` | **PASS** | Tar+gzip + SQLite online backup + per-file SHA-256 verify | Add encrypted backup envelope option & S3 backup target |
| Web Console (`apps/console`) | **IMPLEMENTED AND VERIFIED (build)** | `stowpost/apps/console/` | **PASS** (`tsc -b && vite build`, served at `/`); **NOT RUN** (Playwright Chromium/Firefox/WebKit) | Visual/browser E2E not executed in headless browsers | Run Playwright Chromium/Firefox/WebKit + axe-core checks |
| CLI (`apps/cli`) & Python SDK | **IMPLEMENTED AND VERIFIED** | `stowpost/apps/cli/main.py`, `stowpost/packages/sdk-python/` | **PASS** (tested against live `uvicorn` HTTP server) | TypeScript SDK (`packages/sdk-js`) typecheck/runtime tests not run separately | Publish & run JS SDK Vitest/Node tests |
| Docker, Compose, Caddy, K8s | **IMPLEMENTED BUT UNVERIFIED** | `stowpost/Dockerfile`, `stowpost/compose.yaml`, `stowpost/infrastructure/` | **BLOCKED** (`docker` CLI not installed on host) | Validated structurally by inspection only | Build & run `docker compose up -d --build` on Docker host |
| Dynamic App Runtime (Section 12) | **NOT IMPLEMENTED** | N/A | **NOT RUN** | Intentionally deferred (Phase 9) behind container isolation boundary | Implement isolated container runner with cgroup limits |

---

## 2. Actual Test Execution Summary

1. **Upstream `Telegram-Drive` baseline checks:**
   - `node .\Telegram-Drive\scripts\check-test-policy.cjs` → **PASS**
   - `node .\Telegram-Drive\scripts\check-rust-formatting.cjs` → **PASS**
   - `node .\Telegram-Drive\scripts\check-baseline-expiry.cjs` → **PASS**
   - `cargo test` / Playwright in `Telegram-Drive` → **BLOCKED / NOT RUN** (`cargo`/`rustc` absent on host)
2. **STOWPOST Console build (`npm run build --prefix .\stowpost\apps\console`):** → **PASS** (`tsc -b && vite build`, `dist/assets/index-Dp1tLYK2.js` 296.82 kB)
3. **STOWPOST Automated Pytest Suite (`.venv/Scripts/python -m pytest stowpost/tests -v`):** → **PASS (8/8)**
   - `test_tdenc2_upstream_vectors_compatibility` → **PASS** (verified against `current-envelope.tdenc` & `v3.9.8-envelope.tdenc`)
   - `test_tdenc2_encrypt_decrypt_roundtrip_and_tamper_rejection` → **PASS**
   - `test_tdmp1_manifest_and_telegram_constraints` → **PASS**
   - `test_end_to_end_30_step_acceptance` → **PASS** (full 30-step workflow with live `ffmpeg`, HTTP `206`/`416`, HLS, WebP, temp expiration, site deploy/rollback, restart persistence, backup & isolated restore SHA-256)
   - `test_cli_and_python_sdk_against_live_server` → **PASS** (live `uvicorn` TCP server)
   - `test_s3_subset_and_multipart_and_unicode` → **PASS** (zero-byte, Tamil UTF-8 keys, CopyObject, Multipart)
   - `test_webdav_and_provider_migration_and_zip_slip` → **PASS**
   - `test_sync_engine_conflicts_and_mass_deletion_guard` → **PASS**
4. **STOWPOST Local Performance Benchmark (`benchmark_local.py`):** → **PASS** (`metadata_list_p95_ms: 12.28 ms`, `cached_image_p95_ms: 12.47 ms` over 200 seeded objects)
5. **Docker Compose / Live S3 / Live Telegram / Playwright Cross-Browser:** → **NOT RUN / BLOCKED** (Docker not installed; no external S3 or authorized Telegram session credentials in test env).

---

## 3. Release Preparation Checklist

- [x] `LICENSE` (`GPL-3.0-only`) and `NOTICE` (preserving Cameron Amer upstream attribution) present
- [x] Upstream `Telegram-Drive/` and its `$5` supporter system isolated and untouched
- [x] First-run setup, local storage, API, media, sites, sync, CLI, Python SDK, and backup/restore passing automated tests
- [ ] Execute `docker compose up -d --build` on a Docker-enabled Linux host
- [ ] Run Playwright browser suite across Chromium, Firefox, and WebKit
- [ ] Run 100,000-object scale & k6 load benchmark against PostgreSQL + Valkey + S3 (Profile B/C)
