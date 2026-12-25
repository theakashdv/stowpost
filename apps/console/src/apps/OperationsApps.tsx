import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  CheckCircle2,
  KeyRound,
  Layers,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Trash2,
  XCircle,
} from 'lucide-react';
import { FormEvent, useState } from 'react';
import {
  ApiKeyRecord,
  apiFetch,
  AuditEvent,
  formatBytes,
  formatDate,
  getErrorMessage,
  MeResp,
  MemberWorkspace,
  OperatingMode,
  ProcessingJob,
  TusUploadRecord,
  WorkspaceEventRecord,
} from '../api';
import { ShortcutActionId, useWorkspaceStore } from '../store/workspaceStore';

/* ── 1. Transfer Manager (TUS Resumable Uploads) ─────────────────────── */

export function TransfersApp({ onStatus }: { onStatus: (msg: string, isError?: boolean) => void }) {
  const qc = useQueryClient();
  const tusQuery = useQuery({
    queryKey: ['tus-uploads'],
    queryFn: () => apiFetch<TusUploadRecord[]>('/v1/tus'),
  });

  const abortMut = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/v1/tus/${id}`, {
        method: 'DELETE',
        headers: { 'Tus-Resumable': '1.0.0' },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['tus-uploads'] });
      onStatus('Aborted resumable upload and released reserved quota.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const rows = tusQuery.data ?? [];

  return (
    <div className="panel">
      <div className="topbar" style={{ marginBottom: 8 }}>
        <div>
          <strong>Transfer Manager (TUS v1.0.0)</strong>
          <div className="muted" style={{ fontSize: 11 }}>
            Server-persisted resumable uploads bound cleanly to owner &amp; quota
          </div>
        </div>
        <button type="button" className="btn btn-sm" onClick={() => tusQuery.refetch()}>
          <RefreshCw size={12} /> Refresh
        </button>
      </div>

      {rows.length === 0 ? (
        <p className="muted" style={{ margin: 0 }}>
          No active or recent resumable transfers recorded.
        </p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Object Key</th>
                <th>Confirmed / Total</th>
                <th>Status</th>
                <th>Updated</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((u) => {
                const pct = u.upload_length > 0 ? Math.round((u.upload_offset / u.upload_length) * 100) : 100;
                return (
                  <tr key={u.id}>
                    <td className="mono">{u.object_key}</td>
                    <td className="tabular">
                      {formatBytes(u.upload_offset)} / {formatBytes(u.upload_length)} ({pct}%)
                    </td>
                    <td>
                      <span className={`badge ${u.status === 'completed' ? 'badge-ok' : 'badge-cobalt'}`}>
                        {u.status}
                      </span>
                    </td>
                    <td className="tabular">{formatDate(u.updated_at)}</td>
                    <td>
                      {(u.status === 'created' || u.status === 'uploading') && (
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() => abortMut.mutate(u.id)}
                        >
                          <Trash2 size={11} /> Abort
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/* ── 2. Process & Job Manager ────────────────────────────────────────── */

export function ProcessManagerApp({ onStatus }: { onStatus: (msg: string, isError?: boolean) => void }) {
  const qc = useQueryClient();
  const jobsQuery = useQuery({
    queryKey: ['jobs'],
    queryFn: () => apiFetch<ProcessingJob[]>('/v1/jobs'),
  });

  const cancelMut = useMutation({
    mutationFn: (id: string) => apiFetch(`/v1/jobs/${id}/cancel`, { method: 'POST' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['jobs'] });
      onStatus('Background job cancelled.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const retryMut = useMutation({
    mutationFn: (id: string) => apiFetch(`/v1/jobs/${id}/retry`, { method: 'POST' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['jobs'] });
      onStatus('Dead-letter/failed job requeued.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const jobs = jobsQuery.data ?? [];

  return (
    <div className="panel">
      <div className="topbar" style={{ marginBottom: 8 }}>
        <strong>Background Processes &amp; Worker Leases</strong>
        <button type="button" className="btn btn-sm" onClick={() => jobsQuery.refetch()}>
          <RefreshCw size={12} /> Refresh
        </button>
      </div>
      {jobs.length === 0 ? (
        <p className="muted" style={{ margin: 0 }}>No queued or historical background jobs.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Job ID</th>
                <th>Operation</th>
                <th>Status</th>
                <th>Attempts</th>
                <th>Last Error</th>
                <th>Controls</th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={j.id}>
                  <td className="mono">{j.id.slice(0, 8)}</td>
                  <td>{j.job_type}</td>
                  <td>
                    <span className={`badge ${j.status === 'completed' ? 'badge-ok' : j.status === 'dead_letter' ? 'badge-danger' : 'badge-cobalt'}`}>
                      {j.status}
                    </span>
                  </td>
                  <td className="tabular">{j.attempts}/{j.max_attempts}</td>
                  <td className="muted">{j.error_message || '—'}</td>
                  <td>
                    <div className="row-actions">
                      {(j.status === 'queued' || j.status === 'running') && (
                        <button type="button" className="btn btn-sm btn-danger" onClick={() => cancelMut.mutate(j.id)}>
                          <XCircle size={11} /> Cancel
                        </button>
                      )}
                      {(j.status === 'dead_letter' || j.status === 'failed') && (
                        <button type="button" className="btn btn-sm" onClick={() => retryMut.mutate(j.id)}>
                          <RotateCcw size={11} /> Retry
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/* ── 3. Event Stream & Audit Logs ────────────────────────────────────── */

export function WorkspaceEventsApp({
  events,
  sseConnected,
  onClearEvents,
}: {
  events: WorkspaceEventRecord[];
  sseConnected: boolean;
  onClearEvents: () => void;
}) {
  const activityQuery = useQuery({
    queryKey: ['activity'],
    queryFn: () => apiFetch<AuditEvent[]>('/v1/activity'),
  });

  return (
    <div style={{ display: 'grid', gap: 10 }}>
      <div className="panel">
        <div className="topbar" style={{ marginBottom: 8 }}>
          <div className="row-actions">
            <Activity size={14} />
            <strong>Real-Time Workspace Events</strong>
            <span className={`badge ${sseConnected ? 'badge-ok' : 'badge-warn'}`}>
              {sseConnected ? 'SSE Connected' : 'Polling Fallback'}
            </span>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClearEvents}>
            Clear Buffer
          </button>
        </div>
        {events.length === 0 ? (
          <p className="muted" style={{ margin: 0 }}>Waiting for workspace events...</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Event</th>
                  <th>Summary</th>
                  <th>Time</th>
                </tr>
              </thead>
              <tbody>
                {events.map((e) => (
                  <tr key={e.id}>
                    <td className="mono">{e.id}</td>
                    <td><span className="badge badge-cobalt">{e.event_type}</span></td>
                    <td>{e.summary}</td>
                    <td className="tabular">{formatDate(e.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="panel">
        <div className="topbar" style={{ marginBottom: 8 }}>
          <strong>Immutable Audit Trail</strong>
          <button type="button" className="btn btn-sm" onClick={() => activityQuery.refetch()}>
            <RefreshCw size={12} /> Refresh
          </button>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Action</th>
                <th>Resource</th>
                <th>ID</th>
                <th>Timestamp</th>
              </tr>
            </thead>
            <tbody>
              {(activityQuery.data ?? []).map((ev) => (
                <tr key={ev.id}>
                  <td className="mono">{ev.action}</td>
                  <td>{ev.resource_type}</td>
                  <td className="mono">{ev.resource_id}</td>
                  <td className="tabular">{formatDate(ev.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

/* ── 4. Multi-Workspace Switcher, Users & API Keys ───────────────────── */

export function IdentityWorkspacesApp({
  me,
  onStatus,
  onWorkspaceSwitched,
}: {
  me: MeResp;
  onStatus: (msg: string, isError?: boolean) => void;
  onWorkspaceSwitched: () => void;
}) {
  const qc = useQueryClient();
  const [wsName, setWsName] = useState('');
  const [keyName, setKeyName] = useState('');
  const [keyScopes, setKeyScopes] = useState('*');
  const [createdToken, setCreatedToken] = useState<string | null>(null);

  const workspacesQuery = useQuery({
    queryKey: ['member-workspaces'],
    queryFn: () => apiFetch<MemberWorkspace[]>('/v1/workspaces/all'),
  });

  const keysQuery = useQuery({
    queryKey: ['api-keys'],
    queryFn: () => apiFetch<ApiKeyRecord[]>('/v1/auth/api-keys'),
  });

  const createWsMut = useMutation({
    mutationFn: () =>
      apiFetch<MemberWorkspace>('/v1/workspaces', {
        method: 'POST',
        body: JSON.stringify({ name: wsName.trim() }),
      }),
    onSuccess: (created) => {
      setWsName('');
      qc.invalidateQueries({ queryKey: ['member-workspaces'] });
      onStatus(`Created workspace "${created.name}".`);
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const switchWsMut = useMutation({
    mutationFn: (workspaceId: string) =>
      apiFetch('/v1/workspaces/switch', {
        method: 'POST',
        body: JSON.stringify({ workspace_id: workspaceId }),
      }),
    onSuccess: () => {
      onWorkspaceSwitched();
      onStatus('Switched active workspace.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const createKeyMut = useMutation({
    mutationFn: () =>
      apiFetch<{ api_key?: string; raw_key?: string; key?: string }>('/v1/auth/api-keys', {
        method: 'POST',
        body: JSON.stringify({
          name: keyName.trim(),
          scopes: keyScopes.split(',').map((s) => s.trim()).filter(Boolean),
        }),
      }),
    onSuccess: (res) => {
      setKeyName('');
      setCreatedToken(res.api_key || res.raw_key || res.key || null);
      qc.invalidateQueries({ queryKey: ['api-keys'] });
      onStatus('Scoped API key created. Copy immediately; shown only once.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const revokeKeyMut = useMutation({
    mutationFn: (id: string) => apiFetch(`/v1/auth/api-keys/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['api-keys'] });
      onStatus('API key revoked.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  return (
    <div style={{ display: 'grid', gap: 10 }}>
      <div className="panel">
        <div className="topbar" style={{ marginBottom: 8 }}>
          <div>
            <strong><Layers size={14} style={{ verticalAlign: 'middle' }} /> Workspaces &amp; Isolation</strong>
            <div className="muted" style={{ fontSize: 11 }}>
              Signed in as {me.email} ({me.role}) · Active workspace: <span className="mono">{me.workspace_id}</span>
            </div>
          </div>
          <form
            onSubmit={(e: FormEvent) => {
              e.preventDefault();
              if (wsName.trim()) createWsMut.mutate();
            }}
            style={{ display: 'flex', gap: 6 }}
          >
            <input
              className="input"
              placeholder="New workspace name"
              value={wsName}
              onChange={(e) => setWsName(e.target.value)}
            />
            <button type="submit" className="btn btn-sm btn-primary">
              <Plus size={12} /> Create Workspace
            </button>
          </form>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>ID</th>
                <th>Used / Quota</th>
                <th>Role</th>
                <th>Switch</th>
              </tr>
            </thead>
            <tbody>
              {(workspacesQuery.data ?? []).map((ws) => {
                const isActive = ws.id === me.workspace_id;
                return (
                  <tr key={ws.id} className={isActive ? 'row-selected' : undefined}>
                    <td><strong>{ws.name}</strong></td>
                    <td className="mono">{ws.id}</td>
                    <td className="tabular">{formatBytes(ws.used_bytes)} / {formatBytes(ws.quota_bytes)}</td>
                    <td>{ws.member_role || 'owner'}</td>
                    <td>
                      {isActive ? (
                        <span className="badge badge-ok"><CheckCircle2 size={10} /> Active</span>
                      ) : (
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => switchWsMut.mutate(ws.id)}
                          disabled={switchWsMut.isPending}
                        >
                          Switch Workspace
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      <div className="panel">
        <div className="topbar" style={{ marginBottom: 8 }}>
          <strong><KeyRound size={14} style={{ verticalAlign: 'middle' }} /> Scoped API Keys</strong>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (keyName.trim()) createKeyMut.mutate();
            }}
            style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}
          >
            <input className="input" placeholder="key-name" value={keyName} onChange={(e) => setKeyName(e.target.value)} required />
            <input className="input mono" value={keyScopes} onChange={(e) => setKeyScopes(e.target.value)} aria-label="Scopes" />
            <button type="submit" className="btn btn-sm btn-primary">Generate Key</button>
          </form>
        </div>

        {createdToken && (
          <div className="banner banner-ok">
            <span className="mono" style={{ wordBreak: 'break-all' }}>{createdToken}</span>
            <button type="button" className="btn btn-sm" onClick={() => setCreatedToken(null)}>Hide</button>
          </div>
        )}

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Prefix</th>
                <th>Scopes</th>
                <th>Status</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {(keysQuery.data ?? []).map((k) => (
                <tr key={k.id}>
                  <td>{k.name}</td>
                  <td className="mono">{k.key_prefix}</td>
                  <td className="mono">{k.scopes_json || '[]'}</td>
                  <td>{k.revoked_at ? <span className="badge badge-danger">Revoked</span> : <span className="badge badge-ok">Active</span>}</td>
                  <td>
                    {!k.revoked_at && (
                      <button type="button" className="btn btn-sm btn-danger" onClick={() => revokeKeyMut.mutate(k.id)}>
                        Revoke
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

/* ── 5. Console Settings & Keyboard Shortcut Editor ──────────────────── */

export function SettingsApp({ onSavePreferences, onStatus }: { onSavePreferences: () => void; onStatus: (msg: string) => void }) {
  const { mode, setMode, theme, setTheme, density, setDensity, shortcuts, setShortcut, resetLayout } = useWorkspaceStore();

  const labels: Array<{ id: ShortcutActionId; title: string }> = [
    { id: 'commandPalette', title: 'Open Command Palette' },
    { id: 'toggleExplorer', title: 'Toggle Resource Explorer Sidebar' },
    { id: 'globalSearch', title: 'Open DAM & Global Search' },
    { id: 'saveEditor', title: 'Save Active Editor / Preferences' },
    { id: 'dismissOverlay', title: 'Dismiss Modal / Inspector' },
  ];

  return (
    <div style={{ display: 'grid', gap: 10 }}>
      <div className="panel">
        <div className="topbar" style={{ marginBottom: 8 }}>
          <strong>Appearance, Mode &amp; Density</strong>
          <div className="row-actions">
            <button type="button" className="btn btn-sm btn-primary" onClick={onSavePreferences}>
              <Save size={12} /> Save Workspace Layout
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                resetLayout();
                onStatus('Window layout reset to defaults.');
              }}
            >
              Reset Layout
            </button>
          </div>
        </div>

        <div className="row-actions" style={{ gap: 16 }}>
          <label className="field">
            <span className="metric-label">Operating Mode</span>
            <select className="select" value={mode} onChange={(e) => setMode(e.target.value as OperatingMode)}>
              <option value="workspace">Workspace Mode (Docked)</option>
              <option value="desktop">Desktop Mode (Windows)</option>
              <option value="focus">Focus Mode</option>
            </select>
          </label>
          <label className="field">
            <span className="metric-label">Theme</span>
            <select className="select" value={theme} onChange={(e) => setTheme(e.target.value as 'light' | 'dark')}>
              <option value="light">Light Theme</option>
              <option value="dark">Dark Theme</option>
            </select>
          </label>
          <label className="field">
            <span className="metric-label">Table Row Density</span>
            <select className="select" value={density} onChange={(e) => setDensity(e.target.value as 'compact' | 'comfortable')}>
              <option value="compact">Compact (32px)</option>
              <option value="comfortable">Comfortable (40px)</option>
            </select>
          </label>
        </div>
      </div>

      <div className="panel">
        <strong style={{ display: 'block', marginBottom: 8 }}>Keyboard Shortcut Editor</strong>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Action</th>
                <th>Binding</th>
              </tr>
            </thead>
            <tbody>
              {labels.map((item) => (
                <tr key={item.id}>
                  <td>{item.title}</td>
                  <td>
                    <input
                      className="input mono"
                      value={shortcuts[item.id]}
                      onChange={(e) => setShortcut(item.id, e.target.value)}
                      aria-label={item.title}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
