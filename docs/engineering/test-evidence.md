# Executed Test Evidence Ledger

## STOWPOST v2.0 (FOUNDRY) — Post-Security Remediation Verification (2026-12-25)

1. **`@stowpost/console@2.0.0` Frontend Build**
   - Command: `npm run build --prefix .\stowpost\apps\console`
   - Result: **PASS** (`tsc -b && vite build`, `1643 modules transformed`, `dist/assets/index-DlCrg9rg.js` `382.26 kB`, `dist/assets/index-646CRl-x.css` `9.13 kB`, exit code `0`).

2. **STOWPOST Pytest Suite (E2E, Compatibility, Storage, V2 Foundry, DAM/Search/Workflows/Plugins/MCP)**
   - Command: `.\stowpost\.venv\Scripts\python.exe -m pytest stowpost/tests -v --rootdir=stowpost -c stowpost/pyproject.toml`
   - Result: **PASS (`11/11` passed, 0 failed in `18.91s`)**
   - Cases verified:
     - `test_tdenc2_upstream_vectors_compatibility` — **PASS**
     - `test_tdenc2_encrypt_decrypt_roundtrip_and_tamper_rejection` — **PASS**
     - `test_tdmp1_manifest_and_telegram_constraints` — **PASS**
     - `test_end_to_end_30_step_acceptance` — **PASS**
     - `test_cli_and_python_sdk_against_live_server` — **PASS**
     - `test_s3_subset_and_multipart_and_unicode` — **PASS**
     - `test_webdav_and_provider_migration_and_zip_slip` — **PASS**
     - `test_sync_engine_conflicts_and_mass_deletion_guard` — **PASS**
     - `test_dam_search_operators_workflows_plugins_and_mcp` — **PASS**
     - `test_storage_pools_placement_replication_and_dedup` — **PASS**
     - `test_rbac_domains_lifecycle_and_portability` — **PASS**

3. **Local Reproducible Performance Benchmark**
   - Command: `.\stowpost\.venv\Scripts\python.exe stowpost/tests/performance/benchmark_local.py`
   - Result: **PASS** (`dataset_objects: 200`, `seed_seconds: 2.862`, `metadata_list_p50_ms: 8.46`, `metadata_list_p95_ms: 12.85`, `cached_image_p50_ms: 6.35`, `cached_image_p95_ms: 7.97`).

4. **Checks Blocked / Not Run in Local Environment**
   - Docker Compose / PostgreSQL / Valkey / Caddy live stack: **BLOCKED** (`docker` CLI absent on host)
   - Live external S3/MinIO / R2 / Telegram MTProto integration: **NOT RUN** (no external endpoints or authorized session credentials)
   - Playwright Chromium / Firefox / WebKit E2E browser run: **NOT RUN**

## Baseline Reference (v1.0.0 — 2026-12-25)
- `npm run build --prefix .\stowpost\apps\console` → **PASS** (`dist/assets/index-Dp1tLYK2.js` `296.82 kB`)
- `pytest stowpost/tests` → **PASS** (`8/8` tests in `12.04s`)
- `benchmark_local.py` → **PASS** (`metadata_list_p95_ms: 12.28`, `cached_image_p95_ms: 12.47`)
