-- STOWPOST v2.0 (FOUNDRY) Additive Migration
-- Preserves all v1.0.0 tables & data intact.

-- Missing foreign-key & query indexes from v1.0.0 audit
CREATE INDEX IF NOT EXISTS idx_ws_members_user ON workspace_members(user_id);
CREATE INDEX IF NOT EXISTS idx_providers_class ON storage_providers(workspace_id, storage_class_default, is_enabled);
CREATE INDEX IF NOT EXISTS idx_buckets_ws ON buckets(workspace_id);
CREATE INDEX IF NOT EXISTS idx_objects_created ON objects(workspace_id, is_deleted, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_objects_bucket_del ON objects(bucket_id, is_deleted);
CREATE INDEX IF NOT EXISTS idx_objects_sha ON objects(workspace_id, sha256);
CREATE INDEX IF NOT EXISTS idx_obj_loc_lookup ON object_locations(object_id, version_id, status);
CREATE INDEX IF NOT EXISTS idx_multipart_ws ON multipart_uploads(workspace_id);
CREATE INDEX IF NOT EXISTS idx_multipart_exp ON multipart_uploads(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_deployments_site ON deployments(site_id, version_number DESC);
CREATE INDEX IF NOT EXISTS idx_deployments_status ON deployments(site_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_domains_ws ON domains(workspace_id);
CREATE INDEX IF NOT EXISTS idx_domains_site ON domains(site_id);
CREATE INDEX IF NOT EXISTS idx_api_keys_ws ON api_keys(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_share_links_ws ON share_links(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_share_links_obj ON share_links(object_id);
CREATE INDEX IF NOT EXISTS idx_sync_map_ws ON sync_mappings(workspace_id);
CREATE INDEX IF NOT EXISTS idx_sync_conflicts_map ON sync_conflicts(mapping_id, resolution);
CREATE INDEX IF NOT EXISTS idx_jobs_ws_status ON processing_jobs(workspace_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_backups_ws ON backups(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_lifecycle_bucket ON lifecycle_rules(bucket_id);
CREATE INDEX IF NOT EXISTS idx_policies_target ON access_policies(workspace_id, target_type, target_id);

-- Unified Storage Fabric: Pools & Placement Decisions
CREATE TABLE IF NOT EXISTS storage_pools (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT 'general',
    storage_class TEXT NOT NULL DEFAULT 'WARM'
        CHECK (storage_class IN ('HOT', 'WARM', 'COLD', 'TEMP', 'PRIVATE', 'BACKUP')),
    replication_count INTEGER NOT NULL DEFAULT 1,
    min_free_bytes INTEGER NOT NULL DEFAULT 0,
    max_object_bytes INTEGER,
    read_preference TEXT NOT NULL DEFAULT 'lowest_latency',
    write_preference TEXT NOT NULL DEFAULT 'highest_priority',
    retention_days INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, name)
);
CREATE INDEX IF NOT EXISTS idx_pools_ws ON storage_pools(workspace_id);

CREATE TABLE IF NOT EXISTS storage_pool_members (
    pool_id TEXT NOT NULL REFERENCES storage_pools(id) ON DELETE CASCADE,
    provider_id TEXT NOT NULL REFERENCES storage_providers(id) ON DELETE CASCADE,
    priority INTEGER NOT NULL DEFAULT 100,
    weight INTEGER NOT NULL DEFAULT 100,
    storage_cost_per_gb REAL NOT NULL DEFAULT 0.0,
    transfer_cost_per_gb REAL NOT NULL DEFAULT 0.0,
    bandwidth_budget_mbps INTEGER,
    maintenance_mode INTEGER NOT NULL DEFAULT 0,
    avg_latency_ms REAL NOT NULL DEFAULT 0.0,
    PRIMARY KEY (pool_id, provider_id)
);

CREATE TABLE IF NOT EXISTS placement_decisions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    object_id TEXT REFERENCES objects(id) ON DELETE SET NULL,
    pool_id TEXT REFERENCES storage_pools(id) ON DELETE SET NULL,
    chosen_provider_id TEXT NOT NULL REFERENCES storage_providers(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    score_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_placement_ws ON placement_decisions(workspace_id, created_at DESC);

-- Tenant-Scoped Content-Addressed Deduplication Blobs
CREATE TABLE IF NOT EXISTS content_blobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    provider_id TEXT NOT NULL REFERENCES storage_providers(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    physical_key TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    ref_count INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE (workspace_id, provider_id, sha256)
);
CREATE INDEX IF NOT EXISTS idx_blobs_lookup ON content_blobs(workspace_id, sha256);

-- Digital Asset Management (Collections, Tags, Saved Searches)
CREATE TABLE IF NOT EXISTS collections (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    color_label TEXT NOT NULL DEFAULT 'cobalt',
    is_smart INTEGER NOT NULL DEFAULT 0,
    smart_query TEXT,
    share_token_hash TEXT UNIQUE,
    share_expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, name)
);

CREATE TABLE IF NOT EXISTS collection_items (
    collection_id TEXT NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    object_id TEXT NOT NULL REFERENCES objects(id) ON DELETE CASCADE,
    added_at TEXT NOT NULL,
    PRIMARY KEY (collection_id, object_id)
);

CREATE TABLE IF NOT EXISTS object_tags (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    object_id TEXT NOT NULL REFERENCES objects(id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT 'slate',
    created_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, object_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_tags_lookup ON object_tags(workspace_id, tag);

CREATE TABLE IF NOT EXISTS saved_searches (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    query TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Declarative Automation Workflows
CREATE TABLE IF NOT EXISTS workflows (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    event_type TEXT NOT NULL,
    bucket_filter TEXT,
    conditions_json TEXT NOT NULL DEFAULT '{}',
    actions_json TEXT NOT NULL DEFAULT '[]',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, name)
);

CREATE TABLE IF NOT EXISTS workflow_runs (
    id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    event_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('completed', 'failed', 'skipped', 'dry_run')),
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wf_runs ON workflow_runs(workspace_id, created_at DESC);

-- Open-Source Plugin Registry
CREATE TABLE IF NOT EXISTS plugins (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    category TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    health_status TEXT NOT NULL DEFAULT 'unknown',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, name)
);

-- Durability & Trash Retention Policies
CREATE TABLE IF NOT EXISTS durability_policies (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    bucket_id TEXT NOT NULL UNIQUE REFERENCES buckets(id) ON DELETE CASCADE,
    profile TEXT NOT NULL DEFAULT 'SINGLE_COPY'
        CHECK (profile IN ('SINGLE_COPY', 'MIRRORED', 'DISTRIBUTED', 'ARCHIVAL', 'CUSTOM')),
    min_replicas INTEGER NOT NULL DEFAULT 1,
    trash_retention_days INTEGER NOT NULL DEFAULT 30,
    created_at TEXT NOT NULL
);
