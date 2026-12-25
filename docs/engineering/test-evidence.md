# Executed Test Evidence Ledger

## STOWPOST 72-Phase Increment (P01–P12 + P27–P29, Uncommitted Working Tree Above `7475272`)

1. **STOWPOST Pytest Suite**
   - Command: `.\stowpost\.venv\Scripts\python.exe -m pytest stowpost/tests -v --rootdir=stowpost -c stowpost/pyproject.toml`
   - Result: **PASS (`13/13` passed, `0` failed in `19.74s`)**
   - Covered Suites:
     - `test_tdenc2_upstream_vectors_compatibility` — **PASS**
     - `test_tdenc2_encrypt_decrypt_roundtrip_and_tamper_rejection` — **PASS**
     - `test_tdmp1_manifest_and_telegram_constraints` — **PASS**
     - `test_end_to_end_30_step_acceptance` — **PASS**
     - `test_cli_and_python_sdk_against_live_server` — **PASS**
     - `test_p04_startup_and_p05_p11_worker_lease_recovery` — **PASS** (P04 restart persistence + P05/P11 two-claimant lease isolation, crash recovery, idempotency, DLQ replay, cancel)
     - `test_p27_p28_p29_interrupted_37pct_resume_delivery_and_restore` — **PASS** (P27/P28/P29 37% disconnect + worker restart + peer 403 + stale 409 + idempotent completion + 1 quota charge + valid SHA-256 + HEAD/206/416/304/If-Range + revoked share 404 + WebP derivative + cross-provider migration + clean machine portability restore)
     - `test_s3_subset_and_multipart_and_unicode` — **PASS**
     - `test_webdav_and_provider_migration_and_zip_slip` — **PASS**
     - `test_sync_engine_conflicts_and_mass_deletion_guard` — **PASS**
     - `test_dam_search_operators_workflows_plugins_and_mcp` — **PASS**
     - `test_storage_pools_placement_replication_and_dedup` — **PASS**
     - `test_rbac_domains_lifecycle_and_portability` — **PASS**

2. **`@stowpost/console@2.0.0` Frontend Build (with `tusClient.ts`)**
   - Command: `npm run build --prefix .\stowpost\apps\console`
   - Result: **PASS** (`tsc -b && vite build`, `1644 modules transformed`, `dist/assets/index-4yRyEEJV.js` `388.87 kB`, exit code `0`).

3. **Blocked / Not Run Optional Checks**
   - **P06 Playwright Chromium / Browser E2E:** **BLOCKED** (`playwright` Python/npm packages and `%LOCALAPPDATA%\ms-playwright` browser cache absent in offline environment).
   - **Compose / Docker Multi-Container Worker (`P05` container runtime):** **BLOCKED** (`docker` CLI absent on Windows host).
   - **Live S3 / SeaweedFS / Ceph / Telegram MTProto (`P16`–`P17`, `P23`–`P25`):** **NOT RUN** (no external containers/endpoints or authorized Telegram credentials).
