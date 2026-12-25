-- STOWPOST P05 / P11 / P27: Worker Leases, Idempotent Jobs, and Resumable Tus Uploads

ALTER TABLE processing_jobs ADD COLUMN worker_id TEXT;
ALTER TABLE processing_jobs ADD COLUMN lease_expires_at TEXT;
ALTER TABLE processing_jobs ADD COLUMN idempotency_key TEXT;

CREATE INDEX IF NOT EXISTS idx_jobs_claim
    ON processing_jobs(status, run_after, lease_expires_at, created_at);

CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_idempotency
    ON processing_jobs(workspace_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS tus_uploads (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL,
    bucket_id TEXT NOT NULL REFERENCES buckets(id) ON DELETE CASCADE,
    provider_id TEXT NOT NULL REFERENCES storage_providers(id),
    object_key TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    storage_class TEXT NOT NULL DEFAULT 'WARM',
    expected_version_id TEXT,
    upload_length INTEGER NOT NULL,
    upload_offset INTEGER NOT NULL DEFAULT 0,
    reserved_bytes INTEGER NOT NULL DEFAULT 0,
    staging_path TEXT NOT NULL,
    upload_metadata_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'created'
        CHECK (status IN ('created', 'uploading', 'finalizing', 'completed', 'aborted', 'expired')),
    finalized_object_id TEXT,
    finalized_version_id TEXT,
    finalized_sha256 TEXT,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tus_ws_status
    ON tus_uploads(workspace_id, status, expires_at);
CREATE INDEX IF NOT EXISTS idx_tus_owner
    ON tus_uploads(workspace_id, user_id, created_at DESC);
