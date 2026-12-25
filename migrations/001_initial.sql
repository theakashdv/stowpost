-- STOWPOST Initial Normalized Metadata Schema (v1)
-- Compatible with SQLite 3.35+ (WAL + Foreign Keys)

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'member', 'viewer')),
    is_active INTEGER NOT NULL DEFAULT 1,
    mfa_enabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    user_agent TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    quota_bytes INTEGER NOT NULL,
    used_bytes INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_members (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'editor', 'viewer')),
    created_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, user_id)
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, slug)
);

CREATE TABLE IF NOT EXISTS storage_providers (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('local', 's3', 'r2', 'telegram', 'webdav')),
    storage_class_default TEXT NOT NULL DEFAULT 'WARM'
        CHECK (storage_class_default IN ('HOT', 'WARM', 'COLD', 'TEMP', 'PRIVATE', 'BACKUP')),
    config_json TEXT NOT NULL,
    encrypted_secrets TEXT,
    capabilities_json TEXT NOT NULL,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    health_status TEXT NOT NULL DEFAULT 'unknown',
    health_detail TEXT,
    last_checked_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, name)
);

CREATE TABLE IF NOT EXISTS buckets (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    visibility TEXT NOT NULL DEFAULT 'private' CHECK (visibility IN ('public', 'private')),
    storage_class TEXT NOT NULL DEFAULT 'WARM'
        CHECK (storage_class IN ('HOT', 'WARM', 'COLD', 'TEMP', 'PRIVATE', 'BACKUP')),
    default_provider_id TEXT NOT NULL REFERENCES storage_providers(id),
    versioning_enabled INTEGER NOT NULL DEFAULT 1,
    quota_bytes INTEGER,
    lifecycle_days INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, name)
);
CREATE INDEX IF NOT EXISTS idx_buckets_project ON buckets(project_id);

CREATE TABLE IF NOT EXISTS objects (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    bucket_id TEXT NOT NULL REFERENCES buckets(id) ON DELETE CASCADE,
    object_key TEXT NOT NULL,
    current_version_id TEXT,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    etag TEXT NOT NULL,
    storage_class TEXT NOT NULL DEFAULT 'WARM'
        CHECK (storage_class IN ('HOT', 'WARM', 'COLD', 'TEMP', 'PRIVATE', 'BACKUP')),
    availability_state TEXT NOT NULL DEFAULT 'available'
        CHECK (availability_state IN ('available', 'pending', 'degraded', 'deleted', 'expired')),
    metadata_json TEXT NOT NULL DEFAULT '{}',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (bucket_id, object_key)
);
CREATE INDEX IF NOT EXISTS idx_objects_bucket_key ON objects(bucket_id, object_key);
CREATE INDEX IF NOT EXISTS idx_objects_workspace ON objects(workspace_id, availability_state);
CREATE INDEX IF NOT EXISTS idx_objects_expires ON objects(expires_at) WHERE expires_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS object_versions (
    id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL REFERENCES objects(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    etag TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE (object_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_obj_versions_obj ON object_versions(object_id);

CREATE TABLE IF NOT EXISTS object_locations (
    id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL REFERENCES objects(id) ON DELETE CASCADE,
    version_id TEXT NOT NULL REFERENCES object_versions(id) ON DELETE CASCADE,
    provider_id TEXT NOT NULL REFERENCES storage_providers(id),
    physical_key TEXT NOT NULL,
    replica_role TEXT NOT NULL DEFAULT 'primary' CHECK (replica_role IN ('primary', 'replica', 'backup')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'migrating', 'stale', 'deleted', 'unavailable')),
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    verified_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_obj_loc_object ON object_locations(object_id, status);
CREATE INDEX IF NOT EXISTS idx_obj_loc_provider ON object_locations(provider_id, status);

CREATE TABLE IF NOT EXISTS multipart_uploads (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    bucket_id TEXT NOT NULL REFERENCES buckets(id) ON DELETE CASCADE,
    provider_id TEXT NOT NULL REFERENCES storage_providers(id),
    object_key TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    storage_class TEXT NOT NULL DEFAULT 'WARM',
    provider_upload_id TEXT,
    status TEXT NOT NULL DEFAULT 'initiated' CHECK (status IN ('initiated', 'completed', 'aborted', 'expired')),
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS multipart_parts (
    upload_id TEXT NOT NULL REFERENCES multipart_uploads(id) ON DELETE CASCADE,
    part_number INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    etag TEXT NOT NULL,
    staging_path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (upload_id, part_number)
);

CREATE TABLE IF NOT EXISTS media_assets (
    id TEXT PRIMARY KEY,
    object_id TEXT NOT NULL UNIQUE REFERENCES objects(id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    media_kind TEXT NOT NULL CHECK (media_kind IN ('image', 'video', 'audio', 'document')),
    width INTEGER,
    height INTEGER,
    duration_seconds REAL,
    codec_video TEXT,
    codec_audio TEXT,
    faststart INTEGER NOT NULL DEFAULT 0,
    poster_object_id TEXT,
    hls_manifest_path TEXT,
    processing_status TEXT NOT NULL DEFAULT 'ready'
        CHECK (processing_status IN ('ready', 'queued', 'processing', 'failed')),
    probe_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_variants (
    id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    variant_key TEXT NOT NULL,
    format TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    quality INTEGER,
    size_bytes INTEGER NOT NULL,
    cache_path TEXT NOT NULL,
    etag TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (asset_id, variant_key)
);

CREATE TABLE IF NOT EXISTS temporary_objects (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    object_id TEXT NOT NULL UNIQUE REFERENCES objects(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    ttl_seconds INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    expired_locked INTEGER NOT NULL DEFAULT 0,
    cleaned_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_temp_expires ON temporary_objects(expires_at, cleaned_at);

CREATE TABLE IF NOT EXISTS lifecycle_rules (
    id TEXT PRIMARY KEY,
    bucket_id TEXT NOT NULL REFERENCES buckets(id) ON DELETE CASCADE,
    prefix TEXT NOT NULL DEFAULT '',
    expire_days INTEGER,
    transition_class TEXT,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_mappings (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    bucket_id TEXT NOT NULL REFERENCES buckets(id) ON DELETE CASCADE,
    local_path TEXT NOT NULL,
    remote_prefix TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT 'bidirectional'
        CHECK (direction IN ('upload_only', 'download_only', 'bidirectional')),
    exclusions_json TEXT NOT NULL DEFAULT '[]',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    last_synced_at TEXT,
    status TEXT NOT NULL DEFAULT 'idle',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_snapshots (
    mapping_id TEXT NOT NULL REFERENCES sync_mappings(id) ON DELETE CASCADE,
    relative_path TEXT NOT NULL,
    local_sha256 TEXT,
    remote_sha256 TEXT,
    size_bytes INTEGER NOT NULL,
    local_mtime REAL,
    remote_updated_at TEXT,
    status TEXT NOT NULL DEFAULT 'synced',
    PRIMARY KEY (mapping_id, relative_path)
);

CREATE TABLE IF NOT EXISTS sync_conflicts (
    id TEXT PRIMARY KEY,
    mapping_id TEXT NOT NULL REFERENCES sync_mappings(id) ON DELETE CASCADE,
    relative_path TEXT NOT NULL,
    local_sha256 TEXT,
    remote_sha256 TEXT,
    local_size INTEGER,
    remote_size INTEGER,
    resolution TEXT CHECK (resolution IN ('keep_local', 'keep_remote', 'keep_both', 'skip', 'review_later')),
    resolved_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sites (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    spa_fallback INTEGER NOT NULL DEFAULT 1,
    not_found_page TEXT NOT NULL DEFAULT '404.html',
    headers_json TEXT NOT NULL DEFAULT '{}',
    redirects_json TEXT NOT NULL DEFAULT '[]',
    active_deployment_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deployments (
    id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    source_type TEXT NOT NULL CHECK (source_type IN ('zip', 'directory', 'bucket', 'git', 'api')),
    status TEXT NOT NULL CHECK (status IN ('building', 'ready', 'active', 'rolled_back', 'failed')),
    storage_dir TEXT NOT NULL,
    file_count INTEGER NOT NULL DEFAULT 0,
    total_bytes INTEGER NOT NULL DEFAULT 0,
    checksum TEXT NOT NULL DEFAULT '',
    build_log TEXT NOT NULL DEFAULT '',
    is_immutable INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE (site_id, version_number)
);

CREATE TABLE IF NOT EXISTS domains (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    hostname TEXT NOT NULL UNIQUE,
    verification_token TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0,
    https_enabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    verified_at TEXT
);

CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    key_prefix TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    scopes_json TEXT NOT NULL,
    expires_at TEXT,
    revoked_at TEXT,
    last_used_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS access_policies (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    target_type TEXT NOT NULL CHECK (target_type IN ('bucket', 'project', 'site', 'object')),
    target_id TEXT NOT NULL,
    principal_type TEXT NOT NULL CHECK (principal_type IN ('public', 'user', 'api_key', 'role')),
    principal_id TEXT NOT NULL,
    actions_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS share_links (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    object_id TEXT NOT NULL REFERENCES objects(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    password_hash TEXT,
    max_downloads INTEGER,
    download_count INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processing_jobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    job_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled', 'dead_letter')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    run_after TEXT NOT NULL,
    error_message TEXT,
    result_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_poll ON processing_jobs(status, run_after);

CREATE TABLE IF NOT EXISTS transfer_jobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    direction TEXT NOT NULL CHECK (direction IN ('upload', 'download', 'migrate', 'sync')),
    object_id TEXT,
    provider_id TEXT NOT NULL,
    total_bytes INTEGER NOT NULL DEFAULT 0,
    transferred_bytes INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued',
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_records (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    metric TEXT NOT NULL,
    value_bytes INTEGER NOT NULL DEFAULT 0,
    value_count INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    id TEXT PRIMARY KEY,
    workspace_id TEXT,
    actor_id TEXT,
    actor_type TEXT NOT NULL,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    request_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_ws ON audit_events(workspace_id, created_at);

CREATE TABLE IF NOT EXISTS backups (
    id TEXT PRIMARY KEY,
    workspace_id TEXT,
    archive_path TEXT NOT NULL,
    checksum_sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    object_count INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'created',
    verified_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS restore_operations (
    id TEXT PRIMARY KEY,
    backup_id TEXT REFERENCES backups(id),
    target_dir TEXT NOT NULL,
    status TEXT NOT NULL,
    verified_files INTEGER NOT NULL DEFAULT 0,
    failed_files INTEGER NOT NULL DEFAULT 0,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

-- FTS5 full-text object search index (synced by metadata layer)
CREATE VIRTUAL TABLE IF NOT EXISTS objects_fts USING fts5(
    object_id UNINDEXED,
    bucket_id UNINDEXED,
    object_key,
    mime_type
);
