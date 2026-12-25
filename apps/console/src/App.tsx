import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Archive,
  Clock,
  Command,
  FolderOpen,
  Globe,
  HardDrive,
  Image as ImageIcon,
  KeyRound,
  Layers,
  LayoutDashboard,
  LogOut,
  Moon,
  RefreshCw,
  Search,
  Sun,
  Upload,
  Video,
  Workflow,
  X,
} from 'lucide-react';
import { FormEvent, ReactNode, useCallback, useEffect, useState } from 'react';
import {
  ApiKeyRecord,
  apiFetch,
  AuditEvent,
  BackupRecord,
  Bucket,
  DeploymentRecord,
  formatBytes,
  formatDate,
  getErrorMessage,
  HealthResp,
  MeResp,
  ProcessingJob,
  Project,
  SectionId,
  SiteRecord,
  StorageObject,
  StorageProvider,
  SyncMapping,
  UsageResp,
} from './api';
import { CommandPalette, PaletteNavItem } from './components/CommandPalette';
import { ObjectInspector } from './components/ObjectInspector';
import { StowpostLogo } from './Logo';
import {
  abortTusUpload,
  clearTusCursors,
  TusProgress,
  tusCursorKey,
  uploadFileResumable,
} from './tusClient';
import { DamSearchView } from './views/DamSearchView';
import {
  BackupsDiagnosticsView,
  ProvidersView,
  SitesDomainsView,
  SyncView,
} from './views/OperationsViews';
import { PoolsView } from './views/PoolsView';
import { WorkflowsPluginsView } from './views/WorkflowsPluginsView';

const queryClient = new QueryClient();

function AuthGate({ needsSetup, onDone }: { needsSetup: boolean; onDone: () => void }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('Administrator');
  const [workspaceName, setWorkspaceName] = useState('Default Workspace');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (needsSetup) {
        await apiFetch('/v1/auth/setup', {
          method: 'POST',
          body: JSON.stringify({
            email,
            password,
            display_name: displayName,
            workspace_name: workspaceName,
          }),
        });
      } else {
        await apiFetch('/v1/auth/login', {
          method: 'POST',
          body: JSON.stringify({ email, password }),
        });
      }
      onDone();
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main style={{ maxWidth: 420, margin: '72px auto', padding: 20 }}>
      <div className="panel">
        <div style={{ marginBottom: 16 }}>
          <StowpostLogo />
        </div>
        <h1 style={{ fontSize: 18, margin: '0 0 6px' }}>
          {needsSetup ? 'Initial Administrator Setup' : 'Sign in to STOWPOST'}
        </h1>
        <p className="muted" style={{ margin: '0 0 16px' }}>
          {needsSetup
            ? 'Create the local administrator account and default workspace.'
            : 'Authenticate with your self-hosted STOWPOST credentials.'}
        </p>
        <form onSubmit={submit} style={{ display: 'grid', gap: 10 }}>
          {needsSetup && (
            <>
              <label className="field">
                <span className="metric-label">Display Name</span>
                <input
                  className="input"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span className="metric-label">Workspace Name</span>
                <input
                  className="input"
                  value={workspaceName}
                  onChange={(e) => setWorkspaceName(e.target.value)}
                  required
                />
              </label>
            </>
          )}
          <label className="field">
            <span className="metric-label">Email</span>
            <input
              className="input"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </label>
          <label className="field">
            <span className="metric-label">Password (min 8 chars)</span>
            <input
              className="input"
              type="password"
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>
          {error && (
            <div className="banner banner-error" role="alert" style={{ marginBottom: 0 }}>
              {error}
            </div>
          )}
          <button className="btn btn-primary" type="submit" disabled={busy}>
            {busy ? 'Working...' : needsSetup ? 'Initialize STOWPOST' : 'Sign In'}
          </button>
        </form>
      </div>
    </main>
  );
}

interface NavGroup {
  group: string;
  items: Array<PaletteNavItem & { icon: ReactNode }>;
}

const NAV_GROUPS: NavGroup[] = [
  {
    group: 'Core',
    items: [
      { id: 'overview', label: 'Overview', keywords: 'dashboard usage activity metrics', icon: <LayoutDashboard size={16} /> },
      { id: 'files', label: 'Buckets & Files', keywords: 'objects projects upload storage', icon: <FolderOpen size={16} /> },
      { id: 'dam', label: 'DAM & Search', keywords: 'operators collections tags duplicates', icon: <Search size={16} /> },
    ],
  },
  {
    group: 'Storage Fabric',
    items: [
      { id: 'pools', label: 'Storage Pools', keywords: 'placement decisions replication members', icon: <Layers size={16} /> },
      { id: 'providers', label: 'Storage Providers', keywords: 'local s3 r2 telegram health', icon: <HardDrive size={16} /> },
    ],
  },
  {
    group: 'Delivery & Automation',
    items: [
      { id: 'media', label: 'Media Delivery', keywords: 'images webp video hls stream', icon: <ImageIcon size={16} /> },
      { id: 'sites', label: 'Sites & Domains', keywords: 'static hosting deploy rollback dns', icon: <Globe size={16} /> },
      { id: 'workflows', label: 'Workflows & Plugins', keywords: 'automation rules triggers extensions', icon: <Workflow size={16} /> },
    ],
  },
  {
    group: 'Operations',
    items: [
      { id: 'sync', label: 'Sync & Conflicts', keywords: 'folder mapping jobs worker queue', icon: <RefreshCw size={16} /> },
      { id: 'keys', label: 'API Keys', keywords: 'tokens credentials scopes', icon: <KeyRound size={16} /> },
      { id: 'backups', label: 'Backups & Diagnostics', keywords: 'health quota reconcile portability export gc', icon: <Archive size={16} /> },
    ],
  },
];

const ALL_NAV_ITEMS: PaletteNavItem[] = NAV_GROUPS.flatMap((g) => g.items);

function ConsoleApp() {
  const qc = useQueryClient();
  const [section, setSection] = useState<SectionId>('overview');
  const [theme, setTheme] = useState<'light' | 'dark'>(() => {
    try {
      return localStorage.getItem('stowpost-theme') === 'dark' ? 'dark' : 'light';
    } catch {
      return 'light';
    }
  });
  const [statusBanner, setStatusBanner] = useState<{ text: string; isError: boolean } | null>(null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [inspectedObject, setInspectedObject] = useState<StorageObject | null>(null);
  const [damInitialQuery, setDamInitialQuery] = useState('');

  const [searchQ, setSearchQ] = useState('');
  const [selectedBucket, setSelectedBucket] = useState('');
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [previewObject, setPreviewObject] = useState<StorageObject | null>(null);
  const [tusTask, setTusTask] = useState<{
    file: File;
    bucketId: string;
    progress: TusProgress;
    controller?: AbortController;
  } | null>(null);

  const setStatus = useCallback((text: string, isError = false) => {
    setStatusBanner({ text, isError });
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      localStorage.setItem('stowpost-theme', theme);
    } catch {
      // ignore storage failure
    }
  }, [theme]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const health = useQuery({
    queryKey: ['health'],
    queryFn: () => apiFetch<HealthResp>('/v1/health'),
  });
  const me = useQuery({
    queryKey: ['me'],
    queryFn: () => apiFetch<MeResp>('/v1/auth/me'),
    retry: false,
  });

  const authed = Boolean(me.data);

  const usage = useQuery({
    queryKey: ['usage'],
    queryFn: () => apiFetch<UsageResp>('/v1/usage'),
    enabled: authed,
  });
  const projects = useQuery({
    queryKey: ['projects'],
    queryFn: () => apiFetch<Project[]>('/v1/projects'),
    enabled: authed,
  });
  const buckets = useQuery({
    queryKey: ['buckets'],
    queryFn: () => apiFetch<Bucket[]>('/v1/buckets'),
    enabled: authed,
  });
  const providers = useQuery({
    queryKey: ['providers'],
    queryFn: () => apiFetch<StorageProvider[]>('/v1/providers'),
    enabled: authed,
  });
  const objects = useQuery({
    queryKey: ['objects', selectedBucket, searchQ, includeDeleted],
    queryFn: () => {
      const p = new URLSearchParams();
      if (selectedBucket) p.set('bucket_id', selectedBucket);
      if (searchQ) p.set('q', searchQ);
      if (includeDeleted) p.set('include_deleted', 'true');
      return apiFetch<{ items: StorageObject[] }>(`/v1/objects?${p.toString()}`);
    },
    enabled: authed,
  });
  const sites = useQuery({
    queryKey: ['sites'],
    queryFn: () => apiFetch<SiteRecord[]>('/v1/sites'),
    enabled: authed,
  });
  const deployments = useQuery({
    queryKey: ['deployments'],
    queryFn: () => apiFetch<DeploymentRecord[]>('/v1/deployments'),
    enabled: authed,
  });
  const keys = useQuery({
    queryKey: ['keys'],
    queryFn: () => apiFetch<ApiKeyRecord[]>('/v1/auth/api-keys'),
    enabled: authed,
  });
  const backups = useQuery({
    queryKey: ['backups'],
    queryFn: () => apiFetch<BackupRecord[]>('/v1/backups'),
    enabled: authed,
  });
  const activity = useQuery({
    queryKey: ['activity'],
    queryFn: () => apiFetch<AuditEvent[]>('/v1/activity'),
    enabled: authed,
  });
  const jobs = useQuery({
    queryKey: ['jobs'],
    queryFn: () => apiFetch<ProcessingJob[]>('/v1/jobs'),
    enabled: authed,
  });
  const syncMappings = useQuery({
    queryKey: ['sync-mappings'],
    queryFn: () => apiFetch<SyncMapping[]>('/v1/sync/mappings'),
    enabled: authed,
  });

  const refreshAll = useCallback(() => {
    void qc.invalidateQueries();
  }, [qc]);

  const uploadMut = useMutation({
    mutationFn: async (vars: { bucketId: string; file: File; ttlSeconds?: number }) => {
      const fd = new FormData();
      fd.append('bucket_id', vars.bucketId);
      fd.append('file', vars.file);
      if (vars.ttlSeconds) fd.append('ttl_seconds', String(vars.ttlSeconds));
      return apiFetch(vars.ttlSeconds ? '/v1/temp' : '/v1/objects', { method: 'POST', body: fd });
    },
    onSuccess: () => {
      setStatus('Upload committed and verified.');
      refreshAll();
    },
    onError: (err) => setStatus(getErrorMessage(err), true),
  });

  const createProjectMut = useMutation({
    mutationFn: async (name: string) => {
      const slug = name
        .toLowerCase()
        .replace(/[^a-z0-9-]+/g, '-')
        .replace(/^-|-$/g, '');
      return apiFetch('/v1/projects', { method: 'POST', body: JSON.stringify({ name, slug }) });
    },
    onSuccess: () => {
      setStatus('Project created.');
      refreshAll();
    },
    onError: (err) => setStatus(getErrorMessage(err), true),
  });

  const createBucketMut = useMutation({
    mutationFn: async (vars: {
      project_id: string;
      name: string;
      visibility: string;
      storage_class: string;
      default_provider_id: string | null;
    }) => apiFetch('/v1/buckets', { method: 'POST', body: JSON.stringify(vars) }),
    onSuccess: () => {
      setStatus('Bucket created.');
      refreshAll();
    },
    onError: (err) => setStatus(getErrorMessage(err), true),
  });

  const deleteObjectMut = useMutation({
    mutationFn: (objectId: string) => apiFetch(`/v1/objects/${objectId}`, { method: 'DELETE' }),
    onSuccess: () => {
      setStatus('Object soft-deleted.');
      refreshAll();
    },
    onError: (err) => setStatus(getErrorMessage(err), true),
  });

  const restoreObjectMut = useMutation({
    mutationFn: (objectId: string) => apiFetch(`/v1/objects/${objectId}/restore`, { method: 'POST' }),
    onSuccess: () => {
      setStatus('Object restored.');
      refreshAll();
    },
    onError: (err) => setStatus(getErrorMessage(err), true),
  });

  const hlsMut = useMutation({
    mutationFn: (objectId: string) => apiFetch(`/v1/videos/${objectId}/process`, { method: 'POST' }),
    onSuccess: () => {
      setStatus('HLS transcode job queued.');
      refreshAll();
    },
    onError: (err) => setStatus(getErrorMessage(err), true),
  });

  const createKeyMut = useMutation({
    mutationFn: (name: string) =>
      apiFetch<{ api_key: string }>('/v1/auth/api-keys', {
        method: 'POST',
        body: JSON.stringify({ name, scopes: ['*'] }),
      }),
    onSuccess: (created) => {
      setStatus(`New API Key (save once): ${created.api_key}`);
      refreshAll();
    },
    onError: (err) => setStatus(getErrorMessage(err), true),
  });

  const revokeKeyMut = useMutation({
    mutationFn: (keyId: string) => apiFetch(`/v1/auth/api-keys/${keyId}`, { method: 'DELETE' }),
    onSuccess: () => {
      setStatus('API key revoked.');
      refreshAll();
    },
    onError: (err) => setStatus(getErrorMessage(err), true),
  });

  const reconcileQuotaAction = async () => {
    try {
      const res = await apiFetch<{ used_bytes?: number }>('/v1/workspaces/reconcile-quota', { method: 'POST' });
      setStatus(
        res.used_bytes !== undefined
          ? `Quota reconciled: ${formatBytes(res.used_bytes)} used.`
          : 'Workspace quota reconciled.'
      );
      refreshAll();
    } catch (err) {
      setStatus(getErrorMessage(err), true);
    }
  };

  const exportPortabilityAction = async () => {
    try {
      const res = await fetch('/v1/portability/export', { credentials: 'include' });
      if (!res.ok) {
        const txt = await res.text().catch(() => '');
        throw new Error(txt || `${res.status} ${res.statusText}`);
      }
      const blob = await res.blob();
      const ct = res.headers.get('content-type') || '';
      const ext = ct.includes('zip') ? 'zip' : ct.includes('tar') || ct.includes('gzip') ? 'tar.gz' : 'json';
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `stowpost-portability-export.${ext}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      setStatus('Portability export downloaded.');
    } catch (err) {
      setStatus(getErrorMessage(err), true);
    }
  };

  if (health.isLoading) {
    return <div style={{ padding: 32 }}>Checking STOWPOST node health...</div>;
  }

  if (health.isError) {
    return (
      <main style={{ maxWidth: 520, margin: '64px auto', padding: 20 }}>
        <div className="banner banner-error" role="alert">
          Unable to reach STOWPOST node: {getErrorMessage(health.error)}
        </div>
      </main>
    );
  }

  if (!me.data) {
    return <AuthGate needsSetup={Boolean(health.data?.needs_setup)} onDone={refreshAll} />;
  }

  const activeBucketId = selectedBucket || buckets.data?.[0]?.id || '';
  const activeNav = ALL_NAV_ITEMS.find((n) => n.id === section);
  const providerList = providers.data ?? [];

  return (
    <div className="layout">
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>

      <aside className="sidebar" aria-label="Primary navigation">
        <StowpostLogo />
        <nav className="nav-list">
          {NAV_GROUPS.map((grp) => (
            <div key={grp.group}>
              <div className="nav-group-label">{grp.group}</div>
              {grp.items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className="nav-btn"
                  aria-current={section === item.id ? 'page' : undefined}
                  onClick={() => setSection(item.id)}
                >
                  {item.icon}
                  <span>{item.label}</span>
                </button>
              ))}
            </div>
          ))}
        </nav>

        <div style={{ marginTop: 'auto', display: 'grid', gap: 8 }}>
          <button
            type="button"
            className="btn"
            onClick={() => setTheme((t) => (t === 'light' ? 'dark' : 'light'))}
          >
            {theme === 'light' ? <Moon size={14} /> : <Sun size={14} />}
            <span>{theme === 'light' ? 'Dark Mode' : 'Light Mode'}</span>
          </button>
          <button
            type="button"
            className="btn"
            onClick={async () => {
              try {
                tusTask?.controller?.abort();
                clearTusCursors();
                setTusTask(null);
                await apiFetch('/v1/auth/logout', { method: 'POST' });
                qc.clear();
                refreshAll();
              } catch (err) {
                setStatus(getErrorMessage(err), true);
              }
            }}
          >
            <LogOut size={14} />
            <span>Sign Out</span>
          </button>
        </div>
      </aside>

      <main id="main-content" className="main" tabIndex={-1}>
        <header className="topbar">
          <div>
            <h1 style={{ margin: 0, fontSize: 19 }}>{activeNav?.label}</h1>
            <div className="muted" style={{ fontSize: 12 }}>
              {me.data.email} · {me.data.role} · Node v{health.data?.version} · DB {health.data?.database}
            </div>
          </div>
          <div className="row-actions">
            <button
              type="button"
              className="btn"
              onClick={() => setPaletteOpen(true)}
              aria-label="Open command palette (Ctrl+K)"
            >
              <Command size={14} /> Command Palette <span className="kbd">Ctrl+K</span>
            </button>
            <button type="button" className="btn" onClick={refreshAll}>
              <RefreshCw size={14} /> Refresh
            </button>
          </div>
        </header>

        {statusBanner && (
          <div
            className={`banner ${statusBanner.isError ? 'banner-error' : 'banner-ok'}`}
            role={statusBanner.isError ? 'alert' : 'status'}
          >
            <span style={{ wordBreak: 'break-word' }}>{statusBanner.text}</span>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setStatusBanner(null)}
              aria-label="Dismiss notification"
            >
              <X size={12} />
            </button>
          </div>
        )}

        {section === 'overview' && (
          <>
            <section className="grid-metrics" aria-label="Storage measurements">
              <div className="panel">
                <div className="metric-label">Stored Bytes</div>
                <div className="metric-value">{formatBytes(usage.data?.stored_bytes || 0)}</div>
                <div className="metric-sub">
                  Quota: {usage.data?.quota_bytes ? formatBytes(usage.data.quota_bytes) : 'Unlimited'}
                </div>
              </div>
              <div className="panel">
                <div className="metric-label">Objects</div>
                <div className="metric-value">{usage.data?.object_count ?? 0}</div>
                <div className="metric-sub">Active workspace objects</div>
              </div>
              <div className="panel">
                <div className="metric-label">Temporary Objects</div>
                <div className="metric-value">{usage.data?.temp_object_count ?? 0}</div>
                <div className="metric-sub">TTL-bounded entries</div>
              </div>
              <div className="panel">
                <div className="metric-label">Static Sites</div>
                <div className="metric-value">{usage.data?.site_count ?? 0}</div>
                <div className="metric-sub">Configured sites</div>
              </div>
              <div className="panel">
                <div className="metric-label">Queued Jobs</div>
                <div className="metric-value">{usage.data?.queued_jobs ?? 0}</div>
                <div className="metric-sub">
                  FFmpeg: {health.data?.ffmpeg_available ? 'ready' : 'not detected'}
                </div>
              </div>
            </section>

            <div className="panel">
              <div className="panel-header">
                <h2 className="panel-title">Recent Audit Activity</h2>
              </div>
              {!activity.data?.length ? (
                <p className="muted" style={{ margin: 0 }}>No recorded audit activity yet.</p>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Time</th>
                        <th>Action</th>
                        <th>Resource</th>
                        <th>ID</th>
                      </tr>
                    </thead>
                    <tbody>
                      {activity.data.slice(0, 15).map((ev) => (
                        <tr key={ev.id}>
                          <td className="mono">{formatDate(ev.created_at)}</td>
                          <td className="mono">{ev.action}</td>
                          <td>{ev.resource_type}</td>
                          <td className="mono">{ev.resource_id}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </>
        )}

        {section === 'files' && (
          <>
            <div className="panel" style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const fd = new FormData(e.currentTarget);
                  const name = String(fd.get('pname') || '').trim();
                  if (!name) return;
                  createProjectMut.mutate(name);
                  e.currentTarget.reset();
                }}
                style={{ display: 'flex', gap: 8, alignItems: 'center' }}
              >
                <input name="pname" className="input" placeholder="New project name" required />
                <button className="btn" type="submit" disabled={createProjectMut.isPending}>
                  Create Project
                </button>
              </form>

              {projects.data && projects.data.length > 0 && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const fd = new FormData(e.currentTarget);
                    const dp = String(fd.get('default_provider_id') || '').trim();
                    createBucketMut.mutate({
                      project_id: String(fd.get('project_id') || ''),
                      name: String(fd.get('bname') || ''),
                      visibility: String(fd.get('visibility') || 'private'),
                      storage_class: String(fd.get('storage_class') || 'WARM'),
                      default_provider_id: dp || null,
                    });
                    e.currentTarget.reset();
                  }}
                  style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}
                >
                  <select name="project_id" className="select" aria-label="Project">
                    {projects.data.map((p) => (
                      <option key={p.id} value={p.id}>{p.name}</option>
                    ))}
                  </select>
                  <input name="bname" className="input" placeholder="new-bucket-name" required />
                  <select name="visibility" className="select" aria-label="Visibility">
                    <option value="private">private</option>
                    <option value="public">public</option>
                  </select>
                  <select name="storage_class" className="select" aria-label="Storage class">
                    <option value="WARM">WARM</option>
                    <option value="HOT">HOT</option>
                    <option value="COLD">COLD</option>
                    <option value="PRIVATE">PRIVATE</option>
                  </select>
                  <select name="default_provider_id" className="select" aria-label="Default provider">
                    <option value="">Auto provider</option>
                    {providerList.map((prov) => (
                      <option key={prov.id} value={prov.id}>
                        {prov.name} ({prov.kind})
                      </option>
                    ))}
                  </select>
                  <button className="btn btn-primary" type="submit" disabled={createBucketMut.isPending}>
                    Create Bucket
                  </button>
                </form>
              )}
            </div>

            <div className="panel" style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
              <select
                aria-label="Filter by bucket"
                className="select"
                value={activeBucketId}
                onChange={(e) => setSelectedBucket(e.target.value)}
              >
                <option value="">All buckets</option>
                {buckets.data?.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} ({b.visibility} · {b.storage_class})
                  </option>
                ))}
              </select>
              <input
                aria-label="Search objects"
                className="input"
                placeholder="Filter object keys..."
                value={searchQ}
                onChange={(e) => setSearchQ(e.target.value)}
              />
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={includeDeleted}
                  onChange={(e) => setIncludeDeleted(e.target.checked)}
                />
                <span>Include deleted</span>
              </label>
              {activeBucketId && (
                <label className="btn btn-primary">
                  <Upload size={14} /> Upload Object
                  <input
                    type="file"
                    hidden
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) uploadMut.mutate({ bucketId: activeBucketId, file: f });
                      e.target.value = '';
                    }}
                  />
                </label>
              )}
              {activeBucketId && me.data && (
                <label className="btn">
                  <Upload size={14} /> Resumable Upload (Tus)
                  <input
                    type="file"
                    hidden
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (!f || !me.data) return;
                      const ctrl = new AbortController();
                      setTusTask({
                        file: f,
                        bucketId: activeBucketId,
                        progress: { status: 'uploading', confirmedBytes: 0, totalBytes: f.size },
                        controller: ctrl,
                      });
                      uploadFileResumable({
                        file: f,
                        bucketId: activeBucketId,
                        userEmail: me.data.email,
                        signal: ctrl.signal,
                        onProgress: (p) =>
                          setTusTask((prev) => (prev ? { ...prev, progress: p } : null)),
                      })
                        .then((res) => {
                          setStatus(`Resumable upload completed (${formatBytes(res.confirmedBytes)}).`);
                          qc.invalidateQueries({ queryKey: ['objects'] });
                          qc.invalidateQueries({ queryKey: ['usage'] });
                        })
                        .catch((err) => {
                          if ((err as Error).name === 'AbortError') {
                            setStatus('Resumable upload paused; offset saved for resume.');
                          } else {
                            const msg = getErrorMessage(err);
                            setTusTask((prev) =>
                              prev ? { ...prev, progress: { ...prev.progress, status: 'error', error: msg } } : null
                            );
                            setStatus(msg, true);
                          }
                        });
                      e.target.value = '';
                    }}
                  />
                </label>
              )}
              {activeBucketId && (
                <label className="btn">
                  <Clock size={14} /> Upload Temp (1h)
                  <input
                    type="file"
                    hidden
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) uploadMut.mutate({ bucketId: activeBucketId, file: f, ttlSeconds: 3600 });
                      e.target.value = '';
                    }}
                  />
                </label>
              )}
            </div>

            {tusTask && (
              <div className="panel" aria-label="Resumable upload progress">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                  <div>
                    <strong>Resumable Upload (Tus): {tusTask.file.name}</strong>
                    <div className="muted" style={{ fontSize: 12 }}>
                      Destination bucket: <span className="mono">{tusTask.bucketId}</span> ·{' '}
                      Confirmed {formatBytes(tusTask.progress.confirmedBytes)} / {formatBytes(tusTask.progress.totalBytes)} (
                      {tusTask.progress.totalBytes > 0
                        ? Math.round((tusTask.progress.confirmedBytes / tusTask.progress.totalBytes) * 100)
                        : 100}
                      %) · Status: <strong>{tusTask.progress.status}</strong>
                    </div>
                  </div>
                  <div className="row-actions">
                    {tusTask.progress.status === 'uploading' && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => tusTask.controller?.abort()}
                      >
                        Pause
                      </button>
                    )}
                    {(tusTask.progress.status === 'paused' || tusTask.progress.status === 'error') && me.data && (
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        onClick={() => {
                          const ctrl = new AbortController();
                          setTusTask((prev) =>
                            prev
                              ? { ...prev, controller: ctrl, progress: { ...prev.progress, status: 'uploading', error: undefined } }
                              : null
                          );
                          uploadFileResumable({
                            file: tusTask.file,
                            bucketId: tusTask.bucketId,
                            userEmail: me.data!.email,
                            signal: ctrl.signal,
                            onProgress: (p) =>
                              setTusTask((prev) => (prev ? { ...prev, progress: p } : null)),
                          })
                            .then((res) => {
                              setStatus(`Resumable upload resumed & completed (${formatBytes(res.confirmedBytes)}).`);
                              qc.invalidateQueries({ queryKey: ['objects'] });
                              qc.invalidateQueries({ queryKey: ['usage'] });
                            })
                            .catch((err) => {
                              if ((err as Error).name !== 'AbortError') {
                                setStatus(getErrorMessage(err), true);
                              }
                            });
                        }}
                      >
                        Resume / Retry
                      </button>
                    )}
                    {tusTask.progress.status !== 'completed' && (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        onClick={async () => {
                          tusTask.controller?.abort();
                          if (tusTask.progress.uploadUrl && me.data) {
                            await abortTusUpload(
                              tusTask.progress.uploadUrl,
                              tusCursorKey(me.data.email, tusTask.bucketId, tusTask.file)
                            ).catch(() => {});
                          }
                          setTusTask(null);
                          setStatus('Resumable upload cancelled.');
                        }}
                      >
                        Cancel
                      </button>
                    )}
                    {tusTask.progress.status === 'completed' && (
                      <button type="button" className="btn btn-sm" onClick={() => setTusTask(null)}>
                        Dismiss
                      </button>
                    )}
                  </div>
                </div>
              </div>
            )}

            <div className="panel">
              {!objects.data?.items.length ? (
                <p className="muted" style={{ margin: 0 }}>No objects stored in this view yet.</p>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Key</th>
                        <th>Type</th>
                        <th>Size</th>
                        <th>Class</th>
                        <th>Status</th>
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {objects.data.items.map((obj) => {
                        const isDel = Boolean(obj.is_deleted);
                        return (
                          <tr key={obj.id}>
                            <td className="mono">{obj.object_key}</td>
                            <td>{obj.mime_type}</td>
                            <td>{formatBytes(obj.size_bytes)}</td>
                            <td><span className="badge badge-cobalt">{obj.storage_class}</span></td>
                            <td>
                              <span className={`badge ${isDel ? 'badge-danger' : 'badge-ok'}`}>
                                {isDel ? 'deleted' : 'active'}
                              </span>
                            </td>
                            <td className="row-actions">
                              <button
                                type="button"
                                className="btn btn-sm btn-primary"
                                onClick={() => setInspectedObject(obj)}
                              >
                                Inspect
                              </button>
                              <a className="btn btn-sm" href={`/v1/objects/${obj.id}/download`}>
                                Download
                              </a>
                              {(obj.mime_type.startsWith('image/') || obj.mime_type.startsWith('video/')) && (
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  onClick={() => setPreviewObject(obj)}
                                >
                                  Preview
                                </button>
                              )}
                              {isDel ? (
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  disabled={restoreObjectMut.isPending}
                                  onClick={() => restoreObjectMut.mutate(obj.id)}
                                >
                                  Restore
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  className="btn btn-sm btn-danger"
                                  disabled={deleteObjectMut.isPending}
                                  onClick={() => deleteObjectMut.mutate(obj.id)}
                                >
                                  Delete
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

            {previewObject && (
              <div className="panel">
                <div className="panel-header">
                  <strong>Preview: {previewObject.object_key}</strong>
                  <button type="button" className="btn btn-sm" onClick={() => setPreviewObject(null)}>
                    Close
                  </button>
                </div>
                {previewObject.mime_type.startsWith('image/') ? (
                  <img
                    src={`/images/${previewObject.id}?w=960&format=webp`}
                    alt={previewObject.object_key}
                    style={{ maxWidth: '100%', maxHeight: 420 }}
                  />
                ) : (
                  <video controls src={`/videos/${previewObject.id}`} style={{ maxWidth: '100%', maxHeight: 420 }} />
                )}
              </div>
            )}
          </>
        )}

        {section === 'dam' && (
          <DamSearchView
            initialQuery={damInitialQuery}
            onInspectObject={setInspectedObject}
            onStatus={setStatus}
          />
        )}

        {section === 'pools' && <PoolsView providers={providerList} onStatus={setStatus} />}

        {section === 'providers' && <ProvidersView providers={providerList} onStatus={setStatus} />}

        {section === 'media' && (
          <div className="panel">
            <div className="panel-header">
              <h2 className="panel-title">Media Assets</h2>
            </div>
            <p className="muted" style={{ marginTop: 0 }}>
              Images transform on demand via <code className="mono">/images/&#123;id&#125;?w=640&amp;format=webp</code>.
              Videos stream via HTTP Range (<code className="mono">/videos/&#123;id&#125;</code>) and support FFmpeg HLS generation.
            </p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Object</th>
                    <th>MIME</th>
                    <th>Size</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {(objects.data?.items || [])
                    .filter((o) => o.mime_type.startsWith('image/') || o.mime_type.startsWith('video/'))
                    .map((o) => (
                      <tr key={o.id}>
                        <td className="mono">{o.object_key}</td>
                        <td>{o.mime_type}</td>
                        <td>{formatBytes(o.size_bytes)}</td>
                        <td className="row-actions">
                          <button type="button" className="btn btn-sm" onClick={() => setInspectedObject(o)}>
                            Inspect
                          </button>
                          {o.mime_type.startsWith('image/') ? (
                            <a
                              className="btn btn-sm"
                              target="_blank"
                              rel="noreferrer"
                              href={`/images/${o.id}?w=640&format=webp`}
                            >
                              Open WebP (640px)
                            </a>
                          ) : (
                            <>
                              <a className="btn btn-sm" target="_blank" rel="noreferrer" href={`/videos/${o.id}`}>
                                <Video size={14} /> Stream
                              </a>
                              <button
                                type="button"
                                className="btn btn-sm"
                                disabled={hlsMut.isPending}
                                onClick={() => hlsMut.mutate(o.id)}
                              >
                                Generate HLS
                              </button>
                            </>
                          )}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {section === 'sites' && (
          <SitesDomainsView
            projects={projects.data ?? []}
            sites={sites.data ?? []}
            deployments={deployments.data ?? []}
            onStatus={setStatus}
            onRefreshAll={refreshAll}
          />
        )}

        {section === 'workflows' && <WorkflowsPluginsView onStatus={setStatus} />}

        {section === 'sync' && (
          <SyncView
            buckets={buckets.data ?? []}
            syncMappings={syncMappings.data ?? []}
            jobs={jobs.data ?? []}
            onStatus={setStatus}
            onRefreshAll={refreshAll}
          />
        )}

        {section === 'keys' && (
          <div className="panel">
            <div className="panel-header">
              <h2 className="panel-title">API Keys</h2>
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const fd = new FormData(e.currentTarget);
                const label = String(fd.get('name') || '').trim();
                if (!label) return;
                createKeyMut.mutate(label);
                e.currentTarget.reset();
              }}
              style={{ display: 'flex', gap: 8, marginBottom: 14 }}
            >
              <input name="name" className="input" placeholder="Key label (e.g. ci-deploy)" required />
              <button className="btn btn-primary" type="submit" disabled={createKeyMut.isPending}>
                {createKeyMut.isPending ? 'Generating...' : 'Generate API Key'}
              </button>
            </form>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Prefix</th>
                    <th>Status</th>
                    <th>Created</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {keys.data?.map((k) => (
                    <tr key={k.id}>
                      <td>{k.name}</td>
                      <td className="mono">sp_live_{k.key_prefix}_...</td>
                      <td>
                        <span className={`badge ${k.revoked_at ? 'badge-danger' : 'badge-ok'}`}>
                          {k.revoked_at ? 'revoked' : 'active'}
                        </span>
                      </td>
                      <td className="mono">{formatDate(k.created_at)}</td>
                      <td>
                        {!k.revoked_at && (
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            disabled={revokeKeyMut.isPending}
                            onClick={() => revokeKeyMut.mutate(k.id)}
                          >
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
        )}

        {section === 'backups' && (
          <BackupsDiagnosticsView
            health={health.data}
            usage={usage.data}
            backups={backups.data ?? []}
            role={me.data.role}
            onStatus={setStatus}
            onRefreshAll={refreshAll}
          />
        )}
      </main>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        navItems={ALL_NAV_ITEMS}
        onNavigate={setSection}
        onInspectObject={setInspectedObject}
        onOpenSearchInDam={(q) => {
          setDamInitialQuery(q);
          setSection('dam');
        }}
        onToggleTheme={() => setTheme((t) => (t === 'light' ? 'dark' : 'light'))}
        onRefreshAll={refreshAll}
        onReconcileQuota={() => void reconcileQuotaAction()}
        onExportPortability={() => void exportPortabilityAction()}
      />

      <ObjectInspector
        object={inspectedObject}
        providers={providerList}
        onClose={() => setInspectedObject(null)}
        onStatus={setStatus}
      />
    </div>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ConsoleApp />
    </QueryClientProvider>
  );
}
