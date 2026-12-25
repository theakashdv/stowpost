-- STOWPOST v2.0 (FOUNDRY) Security & Query Performance Additive Indexes

CREATE INDEX IF NOT EXISTS idx_wf_dispatch
    ON workflows(workspace_id, event_type, is_enabled);

CREATE INDEX IF NOT EXISTS idx_wf_runs_idempotent
    ON workflow_runs(workflow_id, event_id, status);

CREATE INDEX IF NOT EXISTS idx_col_items_obj
    ON collection_items(object_id);

CREATE INDEX IF NOT EXISTS idx_saved_searches_ws
    ON saved_searches(workspace_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_pool_members_prov
    ON storage_pool_members(provider_id);

CREATE INDEX IF NOT EXISTS idx_placement_pool
    ON placement_decisions(pool_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_plugins_ws
    ON plugins(workspace_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_durability_ws
    ON durability_policies(workspace_id, created_at DESC);
