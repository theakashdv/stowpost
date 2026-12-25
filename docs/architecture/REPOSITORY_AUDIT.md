# Repository Audit Report — Upstream `Telegram-Drive`

**Audit Date:** 2026-12-25  
**Audited Source:** `c:\Users\theak\OneDrive\Desktop\Telegram-Storage\Telegram-Drive` (shallow clone of `caamer20/Telegram-Drive` at `v4.7.2`)  
**Host Toolchain Verified:** Windows `AMD64`, Node `v26.15.0`, Python `3.12.10` (`sqlite3 3.49.1`), `ffmpeg.exe` & `ffprobe.exe` installed; `cargo`/`rustc` and `docker` **not installed** on host.

---

## 1. Baseline Static Verification Executed

Commands executed from workspace root against `Telegram-Drive/`:
- `node .\Telegram-Drive\scripts\check-test-policy.cjs` → **PASS** (`E2E entrypoints are configured; no retired unit runners remain.`)
- `node .\Telegram-Drive\scripts\check-rust-formatting.cjs` → **PASS** (`Reviewed native paths contain no lines over 200 characters`)
- `node .\Telegram-Drive\scripts\check-baseline-expiry.cjs` → **PASS** (`npm-audit-allowlist.json` and `rust-advisory-baseline.json` valid through `2027-03-05`)
- `cargo fmt` / `cargo clippy` / `cargo test` / `playwright test` → **NOT RUN / BLOCKED** (`cargo`/`rustc` not installed on host; `app/node_modules` not installed).

---

## 2. Architecture & Component Audit

| Source Path | Current Responsibility | Existing Capabilities | Technical Limitations | Reusable Implementation | Required Modification | Migration Risk | Relevant Tests | Classification |
|---|---|---|---|---|---|---|---|---|
| `Telegram-Drive/LICENSE`, `NOTICE` (new) | GPL-3.0-only license & copyright | Copyleft OSS license (`GPL-3.0-only`), Cameron Amer copyright | None | Full license text and attribution rules | Preserve `GPL-3.0-only` and attribute upstream in `stowpost/NOTICE` | Low | `scripts/e2e/assurance.e2e.cjs` | **KEEP** |
| `Telegram-Drive/AGENTS.md`, `SUPPORTER_*` | $5 lifetime supporter contract & Cloudflare Worker | Ed25519 entitlement signing, PayPal Orders v2, D1 + R2 backup scripts | Specific to Telegram Drive desktop/mobile sponsor removal | N/A for STOWPOST | **Isolate completely**: keep untouched in `Telegram-Drive/`, exclude from STOWPOST | Low (if untouched) | `supporter-service/tests/e2e/*.e2e.mjs` | **ISOLATE** |
| `Telegram-Drive/app/src-tauri/src/lib.rs`, `main.rs`, `desktop_*.rs` | Tauri 2 desktop shell, tray, notifications, power, single-instance | Native OS windowing, WebView2/WKWebView/WebKitGTK, tray controls | Tightly coupled to desktop GUI & single-user loopback mode | Desktop lifecycle patterns only | Replace with server/API/gateway + web console for self-hosted infrastructure | Medium | `scripts/e2e/packaged-startup.e2e.cjs` | **DEPRECATE** (for server core) |
| `Telegram-Drive/app/src-tauri/src/commands/auth.rs`, `profiles/login.rs`, `api_secret.rs` | Telegram MTProto auth (QR + Phone E.164 + 2FA) & OS Keyring `api_hash` | `grammers` MTProto session SQLite, strict E.164 phone normalization (`+` + 7–15 digits), `FLOOD_WAIT` handling, isolated per-account profiles | Coupled to Tauri `State` and desktop OS keyring; single interactive desktop user | Phone normalization rules, `FLOOD_WAIT` parsing, profile isolation model | Extract into server-side optional `providers/telegram` adapter with encrypted server credential storage | Medium | `app/src-tauri/src/native_e2e/profiles.rs` | **EXTRACT** |
| `Telegram-Drive/app/src-tauri/src/db.rs`, `db_migrations.rs` | Local SQLite schema (v4) & migration ledger | `app_schema_migrations` checksummed ledger, WAL mode, account-scoped isolation, FTS5 search | Single-tenant desktop schema; no projects, buckets, objects, deployments, or RBAC | Checksummed migration ledger pattern, WAL concurrency guards | Replace with normalized multi-tenant STOWPOST metadata schema (`users`, `workspaces`, `projects`, `buckets`, `objects`, `object_locations`, `deployments`, `sites`, `jobs`, etc.) | Medium | `app/src-tauri/tests/native_e2e.rs` | **REPLACE** (preserve pattern) |
| `Telegram-Drive/app/src-tauri/src/api_routes.rs`, `api_catalog.rs`, `app/src-tauri/api/openapi-v1.json` | Loopback REST API (`127.0.0.1:8550/api/v1`) | `X-API-Key` SHA-256 hash auth, upload batches, pagination, sorting, date/size filters, OpenAPI 3.1 contract | Loopback-only (`127.0.0.1`), Telegram-centric (`message_id`, `folder_id`), no buckets/S3/sites/media transforms | Error code contract, upload batch idempotency/scoping, OpenAPI discipline | Extend into full STOWPOST `/v1/*` API + S3-compatible subset + separate public hosting gateway | Medium | `app/src-tauri/tests/native_e2e.rs` | **EXTEND** |
| `Telegram-Drive/app/src-tauri/src/webdav.rs`, `webdav/encrypted.rs` | Loopback WebDAV server (`127.0.0.1:8551/dav/<token>/`) | Capability URL token (SHA-256 hashed), HTTP Range reads, atomic upload staging, read-only default | Loopback-only, binds to Telegram channels only, refuses TDMP1 | Capability token model, Range handling, atomic staging | Extract & adapt to provider-independent STOWPOST buckets (`providers/webdav`) | Low | `WEBDAV_GUIDE.md` native E2E journeys | **EXTRACT** |
| `Telegram-Drive/app/src-tauri/src/server.rs`, `server/multipart_http.rs`, `transcode.rs`, `fmp4_remux.rs`, `mp4_utils.rs`, `heic.rs` | Loopback media streaming (`14201`), HLS transcode, fMP4, HEIC decode | FFmpeg HLS (`360p`–`1080p`), MP4 fast-start atom check, bounded 5 GB cache, memory-bounded child process containment | Loopback-only; requires Telegram session; no on-demand image resize/WebP/AVIF transforms | FFmpeg quality ladder logic, no-upscale policy, Range `206`/`416` handling, MP4 atom checks | Refactor into STOWPOST `core/media` + `server/gateway` supporting up to `2160p`, poster generation, and bounded image transformations | Medium | `native_e2e/video_preview.rs`, `heic.rs` | **REFACTOR** |
| `Telegram-Drive/app/src-tauri/src/crypto/*`, `Docs/TDENC2_FORMAT.md` | `TDENC2` streaming XChaCha20-Poly1305 encryption & `TDVLT2`/`TDREC2` vaults | Versioned binary envelope, Argon2id + HKDF-SHA-256, chunked AEAD + final SHA-256 record, frozen test vectors | Unaudited beta; shares/WebDAV/HLS restricted; tied to desktop vault unlock | Exact `TDENC2` binary specification & `crypto-vectors/manifest.json` | Preserve read/write compatibility in STOWPOST Telegram/encryption module without inventing custom crypto | High (compatibility) | `crypto-vectors/manifest.json` | **KEEP** (spec & compat) |
| `Telegram-Drive/app/src-tauri/src/multipart.rs`, `Docs/TDMP1_FORMAT.md` | `TDMP1` manifest & multi-part splitting (`<= 1.9 GB` parts, max 128 parts) | Manifest-last publication, manifest-first deletion, per-part SHA-256, Range intersection | Telegram-specific; skipped by Folder Sync and WebDAV | Exact `tdmp/v1` manifest schema & safety invariants | Integrate into `providers/telegram` adapter cleanly; use native multipart for Local/S3 providers | Medium | `Docs/TDMP1_FORMAT.md` assertions | **EXTRACT** |
| `Telegram-Drive/app/src-tauri/src/sync_engine/*` | Bidirectional 3-tree Folder Sync (`Local`, `Remote`, `Synced`) | Mass-deletion guard (`>50%` & `>=2` files), `.td-sync-tmp` atomic staging, NFC collision checks, conflict actions | Coupled to Telegram channels & desktop UI; 50k ceiling | 3-tree planner logic, deletion guard, conflict states (`Keep Local/Remote/Both`) | Refactor into provider-independent `core/synchronization` supporting Local, S3, and Telegram remotes | Medium | `sync_engine/native_fixture.rs` | **REFACTOR** |
| `Telegram-Drive/app/src-tauri/src/bandwidth.rs`, `resumable_upload.rs`, `atomic_fs.rs`, `temp_artifacts.rs` | Transfer pacing, resumable uploads, atomic temp files, cleanup | Atomic temp-file write + rename, weekly quota rollover, startup cleanup | Desktop-local JSON state | Atomic publication & cleanup guarantees | Port into `core/transfers` & `core/lifecycle` backed by DB + Valkey/in-memory | Low | `native_e2e/offline_resume.rs` | **EXTRACT** |
| `Telegram-Drive/app/src/*` | React 19 + Vite + TypeScript + Tailwind 4 + TanStack Query/Virtual desktop UI | Virtualized file grid/list, PDF/Video/Audio/Archive viewers, 24 locales, dark/light themes, WCAG audits | Desktop-first IPC (`@tauri-apps/api`); contains sponsor banner & supporter modal | UI patterns, virtualized Explorer, HLS.js/PDF.js usage, accessibility focus | Build new STOWPOST web console (`apps/console`) with clean cobalt-blue brand, HTTP/REST data layer, zero sponsor/supporter UI | Medium | `app/e2e/*.spec.ts` | **REPLACE** |
| `Telegram-Drive/cli/*` | Rust `td` CLI talking to `127.0.0.1:8550` | `health`, `folders`, `ls`, `search`, `upload`, `download --sha256`, `rm`, `stats`, `dupes` | Loopback-only, Telegram-Drive specific, requires Rust to compile | CLI UX conventions, `--json`, exit codes (`0,2,3,4`), SHA-256 verification | Build `apps/cli` (`stowpost`) covering init/start/status/buckets/upload/download/sync/share/sites/deploy/rollback/backup/restore | Low | `cli` E2E checks | **EXTEND** (in new CLI) |
| `Telegram-Drive/dependency-policy/*`, `deny.toml` | Supply-chain & license policy | Explicit license allowlist, advisory baseline with expiry | Rust/Cargo-focused | Strict license gating philosophy | Maintain equivalent Python + JS dependency/license inventory for STOWPOST | Low | `scripts/check-baseline-expiry.cjs` | **KEEP** (policy) |

---

## 3. Verified Gaps & Missing Environment Prerequisites

1. **Missing Compilers/Runtimes on Host:**
   - `cargo` / `rustc` are not installed on this Windows workstation, so `Telegram-Drive/app/src-tauri` cannot be compiled or tested locally via `cargo test`.
   - `docker` is not installed on this Windows workstation, so Docker Compose container builds/runs cannot execute locally on this host (configurations will be generated and validated syntactically, and container runtime execution reported as `BLOCKED / NOT RUN`).
2. **External Credentials:**
   - Live Telegram MTProto (`api_id`, `api_hash`, user phone session) and external S3/R2 endpoints are not present in this environment. Live Telegram validation is kept strictly separate from controlled local-boundary tests.
3. **Available Local Capabilities Verified:**
   - `Python 3.12.10` + `sqlite3 3.49.1` (with FTS5 support checkable at runtime)
   - `Node v26.15.0` + `npm`
   - `FFmpeg` & `FFprobe` (`C:\Users\theak\AppData\Local\RawSpark\ffmpeg\bin\`)

---

## 4. Acceptance Requirements Derived from Audit

1. **Zero Telegram Dependency at Core:** STOWPOST must boot, authenticate admins/users, manage projects/buckets/objects, serve optimized images, stream HTTP Range / HLS video, deploy & rollback static sites, expire temporary files, and verify backups using **only Local Filesystem + SQLite** (Profile A).
2. **Upstream Preservation:** `Telegram-Drive/` remains untouched and functional for upstream users; STOWPOST lives cleanly in `stowpost/` under `GPL-3.0-only` with proper attribution.
3. **No Fabricated Claims:** Every module implemented in `stowpost/` must have real runnable tests executed against live local processes/databases/FFmpeg; unrun external/Docker/Rust checks must be explicitly labeled `NOT RUN` or `BLOCKED`.
