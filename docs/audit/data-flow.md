# Data Flow Trace (Interface → Persistence → Recovery)

## 1. Object Upload (`POST /v1/objects`)
`Client/Console` → `v1_routes.upload_object` → `require_actor` (session cookie, Bearer token, or `X-API-Key` SHA-256 lookup) → `StorageService.put_object`:
1. Normalizes `object_key` (rejects `..`, NUL, empty segments).
2. Resolves bucket + `StorageClass` + provider via `ProviderRegistry`.
3. Streams upload to `LocalStorageProvider.put_object` (`.tmp-<uuid>` + `fsync` + `os.replace`) computing SHA-256.
4. Enforces `max_upload_bytes`, workspace quota, and bucket quota inside `db.transaction()`.
5. Inserts/updates `objects`, `object_versions`, `object_locations`, `objects_fts` (and `temporary_objects` if TTL).
6. **Failure Recovery:** If DB transaction fails after physical write, `await provider.delete_object(physical_key)` cleans up the orphaned blob.

## 2. Public & Private Media Delivery (`/images/{id}`, `/videos/{id}`)
`Client` → `gateway/routes.py` → `_authorize_object_read` (checks bucket `visibility == 'public'`, Telegram public-serving ban, signed HMAC token, or matching `actor.workspace_id`) → `StorageService.open_object_stream`:
- Images: `ImageService.render_variant` checks deterministic `media_variants` cache → transforms via Pillow in worker thread → writes variant file + metadata → returns `ETag`/`304`/`X-Cache`.
- Videos: `parse_http_range` validates `Range` → streams `206` in 64 KiB chunks or returns `416`.

## 3. Backup & Isolated Restore (`POST /v1/backups`, `POST /v1/backups/restore-verify`)
`BackupService.create_backup` → `sqlite3.Connection.backup()` online snapshot → iterates active objects, hashes & packs into `.tar.gz` with `manifest.json` → `restore_into_isolated_dir` validates tar members against symlink/traversal escapes, runs `PRAGMA integrity_check`, and verifies every restored file's SHA-256 against `manifest.json`.
