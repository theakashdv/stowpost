# STOWPOST 72-Phase Execution Ledger (Sanitized)

Baseline Revision: `7475272609a7e68dedcfe4fbd834679cd0c6b0e8bb86d9efc2ed89d4c5bafe51` (`main`)

## First-Party Code Line Count (Execution Rule 6)
Excludes `.venv`, `node_modules`, `dist`, lockfiles (`package-lock.json`, `requirements.txt`), vendor copies, and binaries across `121` repository files:

| Category | First-Party LOC |
|---|---:|
| Production Source (`core/`, `providers/`, `server/`, `plugins/`, `apps/`, `packages/`) | 21,193 |
| Tests (`tests/`) | 1,557 |
| Migrations (`migrations/`) | 693 |
| Documentation (`docs/`, `*.md`) | 663 |
| Infrastructure / Config | 224 |
| **Total First-Party LOC** | **24,330** |
| **Target (10,000,000) Shortfall** | **9,975,670** |

## Phase Execution Record

| Phase | Owner / Agent | Changed / Inspected Paths | Verification Command & Scope | Result | Remaining Risk / Blocker |
|---|---|---|---|---|---|
| **P01 · Checkout & ownership** | Lead | Clean `main`; `requirements.txt`, `apps/console/package.json`, `server/api/v1_routes.py`, `core/storage/service.py`, `providers/local/provider.py` | `git status --short --branch` + `git rev-parse HEAD` | **PASS** | None |
| **P02 · ECC discovery** | Lead + `ecc-security-auditor` (`e4115415`) | Local ECC inventory (`1,987` agent/skill/rule markdown files) + read-only P01/P05/P27-P29 trace | PowerShell ECC scan + subagent source trace | **PASS** | None |
| **P03 · Upstream boundaries** | Lead | All 10 `Telegram-Drive/` docs, `NOTICE`, `DEPENDENCY_INVENTORY.md`, local `ffmpeg 8.0.1` (`--enable-gpl --enable-version3`) | Doc inspection + `ffmpeg -version` | **PASS** | Supporter path isolated in `Telegram-Drive/` |
| **P04 · Reproducible startup** | Lead | `tests/integration/test_foundry_p04_to_p29.py` | `pytest -v` (`test_p04_startup_and_p05_p11_worker_lease_recovery`) | **PASS** | None |
| **P05 · Worker ownership** | Lead | `migrations/004_worker_leases_and_tus.sql`, `core/config.py`, `compose.yaml`, `server/api/app.py`, `server/workers/runner.py` | Two-claimant lease race + crash expiry test in `pytest` | **PASS** (local SQLite); **BLOCKED** (`compose` multi-container runtime: no Docker CLI) | Live Compose worker container run needs Docker host |
| **P06 · Browser baseline** | Lead | Checked `.venv`, `apps/console`, `LOCALAPPDATA\ms-playwright` | Python import / MS Playwright cache probe | **BLOCKED** | Playwright engine & browser binaries not installed offline |
| **P07 · Metadata migrations** | Lead | `migrations/004_worker_leases_and_tus.sql`, `core/metadata/db.py` | Forward migration apply on existing + fresh DBs (`pytest`) | **PASS** | Interrupted-DDL rollback drill still to expand in dedicated recovery suite |
| **P08 · Identity & scope** | Lead | `core/permissions/auth.py` (`workspace_id` member join), `core/storage/service.py` (`workspace_id` passed in `open_object_stream`) | Two-tenant & same-workspace peer `403` isolation (`pytest`) | **PASS** | None |
| **P09 · Local publication** | Lead | `providers/local/provider.py` (`asyncio.to_thread` open/read/fsync/replace) | Concurrent stream/download + migration checksum checks (`pytest`) | **PASS** | None |
| **P10 · Versions & quotas** | Lead | `core/storage/base.py` (`VersionConflictError`), `core/storage/service.py` (`_check_quota` includes `tus_uploads.reserved_bytes`, `expected_version_id`) | Quota reservation blocks concurrent overcommit; `VersionConflictError` (`pytest`) | **PASS** | None |
| **P11 · Durable work** | Lead | `server/workers/runner.py` (`lease_expires_at`, `_heartbeat` renewal, `attempts < max_attempts`, `cancel_job`, `replay_dead_letter`, `idempotency_key`, `verify_object`) | Lease eviction recovery, idempotent enqueue, DLQ replay & cancel (`pytest`) | **PASS** | None |
| **P12 · Temporary objects** | Lead | `core/lifecycle/gc.py` (expired `tus_uploads` reservation & staging cleanup, read-time expiry guard) | Immediate read denial on expiry + GC (`pytest`) | **PASS** | None |
| **P27 · Tus receiver** | Lead | `core/transfers/tus.py`, `server/api/tus_routes.py`, `server/api/state.py` | 37% disconnect -> `HEAD` -> stale `409` -> resume -> replay idempotency (`pytest`) | **PASS** | None |
| **P28 · Console integration** | Lead | `apps/console/src/tusClient.ts`, `apps/console/src/App.tsx` (Pause/Resume/Cancel + logout cursor wipe) | `npm run build --prefix .\stowpost\apps\console` | **PASS** (build); **NOT RUN** (Playwright Chromium E2E) | Browser E2E blocked on P06 Playwright binary setup |
| **P29 · Public & private delivery** | Lead | `server/api/state.py`, `server/gateway/routes.py`, `server/api/v1_routes.py` | `HEAD`, `200`, `206`, `416`, weak/multi-ETag `304`, `If-Range` fallback, revoked share `404`, HLS playlist ETag (`pytest`) | **PASS** | None |

## Rollback Note
All P05–P29 changes live on an uncommitted working tree above baseline `7475272`; `migrations/004_worker_leases_and_tus.sql` is additive (`ALTER TABLE ... ADD COLUMN` + `CREATE TABLE IF NOT EXISTS tus_uploads`). Reverting working tree files restores `7475272`.
