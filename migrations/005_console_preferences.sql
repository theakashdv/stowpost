-- STOWPOST Console V5.0: Per-user non-sensitive workspace preferences & console layout snapshots

CREATE TABLE IF NOT EXISTS console_preferences (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    mode TEXT NOT NULL DEFAULT 'workspace' CHECK (mode IN ('workspace', 'desktop', 'focus')),
    theme TEXT NOT NULL DEFAULT 'light' CHECK (theme IN ('light', 'dark')),
    density TEXT NOT NULL DEFAULT 'compact' CHECK (density IN ('compact', 'comfortable')),
    state_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, workspace_id)
);
