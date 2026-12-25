# Migration Risks & Technical Debt

## Migration Risks (`docs/audit/migration-risks.md`)
1. **Windows `MAX_PATH` (260 chars):** Mitigated in v1 by compact `physical_key` (`{bucket_id[:8]}/{object_id[:12]}/{version_id[:8]}.blob`); new features (sites, plugins, portability) must keep disk subpaths short.
2. **In-Memory Buffering on Cross-Provider Migration & Image Transform:** `migrate_object_provider` and `ImageService` currently assemble streams in `bytearray()` before writing/transforming. Works for typical assets, unsafe for multi-GB objects until streamed via temp staging files.
3. **OneDrive-Synced Workspace Performance:** Running SQLite WAL or large build caches inside OneDrive folders can trigger file-locking contention; production deployments should place `STOWPOST_DATA_DIR` outside cloud-synced folders.
4. **Schema Upgrade Forward-Compatibility:** `migrations/001_initial.sql` checksum is enforced by `schema_migrations`; all v2.0 tables/columns MUST go into `002_foundry_v2.sql` without altering `001_initial.sql`.

## Technical Debt (`docs/audit/technical-debt.md`)
- Missing `workspace_id` ownership check in `resolve_sync_conflict` SQL `UPDATE`.
- `SyncEngine.create_mapping` uses `path.read_bytes()` to hash local files instead of chunked 64 KiB streaming hashing.
- `StorageService.put_object` replaces objects in place without preserving old `object_locations` if physical cleanup isn't explicit, and lacks content-addressed deduplication/trash purge.
- `apps/console` exposes 8 basic tabs and lacks a command palette, detailed object inspector, pools, DAM, workflows, and plugins UI.
- No TypeScript SDK unit/contract test executed in CI yet.
