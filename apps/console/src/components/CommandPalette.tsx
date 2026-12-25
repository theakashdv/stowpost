import { useQuery } from '@tanstack/react-query';
import { Command as Cmdk } from 'cmdk';
import { AlertTriangle, Search, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import {
  apiFetch,
  asArray,
  ConsoleAppId,
  formatBytes,
  OperatingMode,
  StorageObject,
} from '../api';
import { CONSOLE_APP_REGISTRY } from '../registry/appRegistry';

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  onLaunchApp: (appId: ConsoleAppId, opts?: { props?: Record<string, unknown>; newInstance?: boolean }) => void;
  onInspectObject: (obj: StorageObject) => void;
  onOpenSearchInDam: (query: string) => void;
  onSwitchMode: (mode: OperatingMode) => void;
  onToggleTheme: () => void;
  onReconcileQuota: () => void;
  onRunGc: () => void;
  onResetLayout: () => void;
}

export function CommandPalette({
  open,
  onClose,
  onLaunchApp,
  onInspectObject,
  onOpenSearchInDam,
  onSwitchMode,
  onToggleTheme,
  onReconcileQuota,
  onRunGc,
  onResetLayout,
}: CommandPaletteProps) {
  const [query, setQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [pendingConfirm, setPendingConfirm] = useState<{
    title: string;
    detail: string;
    run: () => void;
  } | null>(null);

  useEffect(() => {
    if (!open) {
      setQuery('');
      setDebouncedQuery('');
      setPendingConfirm(null);
    }
  }, [open]);

  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedQuery(query.trim()), 180);
    return () => window.clearTimeout(t);
  }, [query]);

  const searchQuery = useQuery({
    queryKey: ['palette-search', debouncedQuery],
    queryFn: async () => {
      try {
        return await apiFetch<StorageObject[] | { items: StorageObject[] }>(
          `/v1/search?q=${encodeURIComponent(debouncedQuery)}&limit=8`
        );
      } catch {
        return apiFetch<{ items: StorageObject[] }>(
          `/v1/objects?q=${encodeURIComponent(debouncedQuery)}&limit=8`
        );
      }
    },
    enabled: open && debouncedQuery.length >= 2,
    retry: false,
  });

  if (!open) return null;

  const objects = asArray(searchQuery.data);

  return (
    <div
      className="palette-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Global Command Palette"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="palette-dialog">
        {pendingConfirm ? (
          <div style={{ padding: 14 }}>
            <div className="row-actions" style={{ marginBottom: 8 }}>
              <AlertTriangle size={16} style={{ color: 'var(--warn)' }} />
              <strong>Confirm Operational Command: {pendingConfirm.title}</strong>
            </div>
            <p className="muted" style={{ margin: '0 0 12px' }}>
              {pendingConfirm.detail}
            </p>
            <div className="row-actions">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  pendingConfirm.run();
                  setPendingConfirm(null);
                  onClose();
                }}
              >
                Confirm Execute
              </button>
              <button type="button" className="btn" onClick={() => setPendingConfirm(null)}>
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <Cmdk label="Command Palette" shouldFilter>
            <div className="palette-input-row">
              <Search size={15} className="muted" />
              <Cmdk.Input
                autoFocus
                className="palette-input"
                placeholder="Search applications, files, operators (mime:image/*), or commands..."
                value={query}
                onValueChange={setQuery}
              />
              <button type="button" className="btn btn-sm" onClick={onClose} aria-label="Close palette">
                <X size={12} />
              </button>
            </div>

            <Cmdk.List className="palette-list">
              <Cmdk.Empty className="muted" style={{ padding: '12px 10px' }}>
                No matching application, resource, or command.
              </Cmdk.Empty>

              {debouncedQuery.length >= 2 && (
                <Cmdk.Group heading="Object Search" className="palette-group-title">
                  {objects.map((obj) => (
                    <Cmdk.Item
                      key={`obj-${obj.id}`}
                      value={`${obj.object_key} ${obj.mime_type} ${obj.storage_class} ${debouncedQuery}`}
                      className="palette-item"
                      onSelect={() => {
                        onInspectObject(obj);
                        onClose();
                      }}
                    >
                      <div>
                        <div className="mono" style={{ fontSize: 12 }}>
                          {obj.object_key}
                        </div>
                        <div className="muted" style={{ fontSize: 11 }}>
                          {obj.mime_type} · {formatBytes(obj.size_bytes)} · {obj.id.slice(0, 8)}
                        </div>
                      </div>
                      <span className="badge badge-cobalt">{obj.storage_class}</span>
                    </Cmdk.Item>
                  ))}
                  <Cmdk.Item
                    value={`search-dam ${debouncedQuery}`}
                    className="palette-item"
                    onSelect={() => {
                      onOpenSearchInDam(debouncedQuery);
                      onClose();
                    }}
                  >
                    <span>Search "{debouncedQuery}" in DAM &amp; Operator Search</span>
                    <span className="badge">Search</span>
                  </Cmdk.Item>
                </Cmdk.Group>
              )}

              <Cmdk.Group heading="Applications" className="palette-group-title">
                {CONSOLE_APP_REGISTRY.map((app) => (
                  <Cmdk.Item
                    key={app.id}
                    value={`${app.title} ${app.category} ${app.keywords}`}
                    className="palette-item"
                    onSelect={() => {
                      onLaunchApp(app.id);
                      onClose();
                    }}
                  >
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 12 }}>{app.title}</div>
                      <div className="muted" style={{ fontSize: 11 }}>
                        {app.description}
                      </div>
                    </div>
                    <span className="badge">{app.category}</span>
                  </Cmdk.Item>
                ))}
              </Cmdk.Group>

              <Cmdk.Group heading="Workspace & Operations" className="palette-group-title">
                <Cmdk.Item
                  value="open second file explorer dual window"
                  className="palette-item"
                  onSelect={() => {
                    onLaunchApp('explorer', { newInstance: true });
                    onClose();
                  }}
                >
                  <span>Open Second File Explorer Window</span>
                  <span className="badge">Window</span>
                </Cmdk.Item>
                <Cmdk.Item
                  value="mode workspace"
                  className="palette-item"
                  onSelect={() => {
                    onSwitchMode('workspace');
                    onClose();
                  }}
                >
                  <span>Switch to Workspace Mode (Docked Panels)</span>
                  <span className="badge">Mode</span>
                </Cmdk.Item>
                <Cmdk.Item
                  value="mode desktop floating windows"
                  className="palette-item"
                  onSelect={() => {
                    onSwitchMode('desktop');
                    onClose();
                  }}
                >
                  <span>Switch to Desktop Mode (Floating Windows)</span>
                  <span className="badge">Mode</span>
                </Cmdk.Item>
                <Cmdk.Item
                  value="mode focus distraction free"
                  className="palette-item"
                  onSelect={() => {
                    onSwitchMode('focus');
                    onClose();
                  }}
                >
                  <span>Switch to Focus Mode</span>
                  <span className="badge">Mode</span>
                </Cmdk.Item>
                <Cmdk.Item
                  value="toggle theme light dark"
                  className="palette-item"
                  onSelect={() => {
                    onToggleTheme();
                    onClose();
                  }}
                >
                  <span>Toggle Light / Dark Theme</span>
                  <span className="badge">Theme</span>
                </Cmdk.Item>
                <Cmdk.Item
                  value="reconcile workspace quota calculate bytes"
                  className="palette-item"
                  onSelect={() =>
                    setPendingConfirm({
                      title: 'Reconcile Workspace Quota',
                      detail: 'Recalculates workspaces.used_bytes from active non-deleted objects.',
                      run: onReconcileQuota,
                    })
                  }
                >
                  <span>Reconcile Workspace Storage Quota</span>
                  <span className="badge badge-warn">Confirm</span>
                </Cmdk.Item>
                <Cmdk.Item
                  value="collect expired temporary objects garbage collection"
                  className="palette-item"
                  onSelect={() =>
                    setPendingConfirm({
                      title: 'Run Temporary Storage GC',
                      detail: 'Immediately deletes expired temporary objects and stale Tus/multipart sessions.',
                      run: onRunGc,
                    })
                  }
                >
                  <span>Collect Expired Temporary Files (GC)</span>
                  <span className="badge badge-warn">Confirm</span>
                </Cmdk.Item>
                <Cmdk.Item
                  value="reset workspace window layout"
                  className="palette-item"
                  onSelect={() =>
                    setPendingConfirm({
                      title: 'Reset Saved Window Layout',
                      detail: 'Restores default Workspace panels and window arrangement.',
                      run: onResetLayout,
                    })
                  }
                >
                  <span>Reset Window Layout to Default</span>
                  <span className="badge">Layout</span>
                </Cmdk.Item>
              </Cmdk.Group>
            </Cmdk.List>
          </Cmdk>
        )}
      </div>
    </div>
  );
}
