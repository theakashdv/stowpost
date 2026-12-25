# Backup & Disaster Recovery

## What Backups Include
- Consistent online SQLite snapshot via `sqlite3.Connection.backup()` (`metadata/stowpost.db`)
- Object manifest (`manifest.json`) with per-object `object_id`, `physical_key`, `size_bytes`, and `sha256`
- Active object payloads stored in accessible providers (`objects/...`)

Recovery master keys (`secrets/master.key` or `STOWPOST_MASTER_KEY`) are **never bundled inside backup archives**. Store them separately in your password manager or hardware/KMS vault.

## Create a Backup
Via CLI:
```bash
stowpost --url http://127.0.0.1:8080 --api-key "$STOWPOST_API_KEY" backup
```

Via REST:
```bash
curl -X POST -H "X-API-Key: $STOWPOST_API_KEY" http://127.0.0.1:8080/v1/backups
```

## Restore & Checksum Verification
Never overwrite a live database in place. Restore into an isolated target directory and verify `PRAGMA integrity_check` plus every file's SHA-256:
```bash
stowpost --url http://127.0.0.1:8080 --api-key "$STOWPOST_API_KEY" restore ./stowpost_data/backups/stowpost-backup-xxxx.tar.gz ./isolated_restore
```
