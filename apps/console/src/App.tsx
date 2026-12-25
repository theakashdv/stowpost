import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  Archive,
  Clock,
  Database as DbIcon,
  FolderOpen,
  Globe,
  HardDrive,
  Image as ImageIcon,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Moon,
  RefreshCw,
  Sun,
  Upload,
  Video,
} from 'lucide-react';
import { FormEvent, ReactNode, useEffect, useState } from 'react';
import { apiFetch, formatBytes } from './api';
import { StowpostLogo } from './Logo';

const queryClient = new QueryClient();

type Section =
  | 'overview'
  | 'files'
  | 'media'
  | 'sites'
  | 'providers'
  | 'sync'
  | 'keys'
  | 'backups';

interface HealthResp {
  status: string;
  version: string;
  needs_setup: boolean;
  database: string;
  ffmpeg_available: boolean;
}

interface UsageResp {
  quota_bytes: number;
  used_bytes: number;
  stored_bytes: number;
  object_count: number;
  temp_object_count: number;
  queued_jobs: number;
  site_count: number;
}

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
          body: JSON.stringify({ email, password, display_name: displayName, workspace_name: workspaceName }),
        });
      } else {
        await apiFetch('/v1/auth/login', {
          method: 'POST',
          body: JSON.stringify({ email, password }),
        });
      }
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Authentication failed');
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
        <p style={{ color: 'var(--text-muted)', margin: '0 0 16px' }}>
          {needsSetup
            ? 'Create the local administrator account and default workspace.'
            : 'Authenticate with your self-hosted STOWPOST credentials.'}
        </p>
        <form onSubmit={submit} style={{ display: 'grid', gap: 10 }}>
          {needsSetup && (
            <>
              <label>
                <div className="metric-label">Display Name</div>
                <input className="input" style={{ width: '100%' }} value={displayName} onChange={(e) => setDisplayName(e.target.value)} required />
              </label>
              <label>
                <div className="metric-label">Workspace Name</div>
                <input className="input" style={{ width: '100%' }} value={workspaceName} onChange={(e) => setWorkspaceName(e.target.value)} required />
              </label>
            </>
          )}
          <label>
            <div className="metric-label">Email</div>
            <input className="input" type="email" style={{ width: '100%' }} value={email} onChange={(e) => setEmail(e.target.value)} required />
          </label>
          <label>
            <div className="metric-label">Password (min 8 chars)</div>
            <input className="input" type="password" minLength={8} style={{ width: '100%' }} value={password} onChange={(e) => setPassword(e.target.value)} required />
          </label>
          {error && <div style={{ color: 'var(--danger)' }}>{error}</div>}
          <button className="btn btn-primary" type="submit" disabled={busy}>
            {busy ? 'Working...' : needsSetup ? 'Initialize STOWPOST' : 'Sign In'}
          </button>
        </form>
      </div>
    </main>
  );
}

function ConsoleApp() {
  const qc = useQueryClient();
  const [section, setSection] = useState<Section>('overview');
  const [theme, setTheme] = useState<'light' | 'dark'>('light');
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [searchQ, setSearchQ] = useState('');
  const [selectedBucket, setSelectedBucket] = useState<string>('');
  const [previewObject, setPreviewObject] = useState<any | null>(null);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);

  const health = useQuery({ queryKey: ['health'], queryFn: () => apiFetch<HealthResp>('/v1/health') });
  const me = useQuery({
    queryKey: ['me'],
    queryFn: () => apiFetch<{ email: string; role: string; workspace_id: string }>('/v1/auth/me'),
    retry: false,
  });

  const usage = useQuery({
    queryKey: ['usage'],
    queryFn: () => apiFetch<UsageResp>('/v1/usage'),
    enabled: Boolean(me.data),
  });
  const projects = useQuery({
    queryKey: ['projects'],
    queryFn: () => apiFetch<any[]>('/v1/projects'),
    enabled: Boolean(me.data),
  });
  const buckets = useQuery({
    queryKey: ['buckets'],
    queryFn: () => apiFetch<any[]>('/v1/buckets'),
    enabled: Boolean(me.data),
  });
  const providers = useQuery({
    queryKey: ['providers'],
    queryFn: () => apiFetch<any[]>('/v1/providers'),
    enabled: Boolean(me.data),
  });
  const objects = useQuery({
    queryKey: ['objects', selectedBucket, searchQ],
    queryFn: () => {
      const p = new URLSearchParams();
      if (selectedBucket) p.set('bucket_id', selectedBucket);
      if (searchQ) p.set('q', searchQ);
      return apiFetch<{ items: any[] }>(`/v1/objects?${p.toString()}`);
    },
    enabled: Boolean(me.data),
  });
  const sites = useQuery({
    queryKey: ['sites'],
    queryFn: () => apiFetch<any[]>('/v1/sites'),
    enabled: Boolean(me.data),
  });
  const deployments = useQuery({
    queryKey: ['deployments'],
    queryFn: () => apiFetch<any[]>('/v1/deployments'),
    enabled: Boolean(me.data),
  });
  const keys = useQuery({
    queryKey: ['keys'],
    queryFn: () => apiFetch<any[]>('/v1/auth/api-keys'),
    enabled: Boolean(me.data),
  });
  const backups = useQuery({
    queryKey: ['backups'],
    queryFn: () => apiFetch<any[]>('/v1/backups'),
    enabled: Boolean(me.data),
  });
  const activity = useQuery({
    queryKey: ['activity'],
    queryFn: () => apiFetch<any[]>('/v1/activity'),
    enabled: Boolean(me.data),
  });
  const jobs = useQuery({
    queryKey: ['jobs'],
    queryFn: () => apiFetch<any[]>('/v1/jobs'),
    enabled: Boolean(me.data),
  });
  const syncMappings = useQuery({
    queryKey: ['sync-mappings'],
    queryFn: () => apiFetch<any[]>('/v1/sync/mappings'),
    enabled: Boolean(me.data),
  });

  const refreshAll = () => qc.invalidateQueries();

  const uploadMut = useMutation({
    mutationFn: async (vars: { bucketId: string; file: File; ttlSeconds?: number }) => {
      const fd = new FormData();
      fd.append('bucket_id', vars.bucketId);
      fd.append('file', vars.file);
      if (vars.ttlSeconds) fd.append('ttl_seconds', String(vars.ttlSeconds));
      return apiFetch(vars.ttlSeconds ? '/v1/temp' : '/v1/objects', { method: 'POST', body: fd });
    },
    onSuccess: () => {
      setStatusMsg('Upload committed and verified.');
      refreshAll();
    },
    onError: (e: Error) => setStatusMsg(`Error: ${e.message}`),
  });

  if (health.isLoading) {
    return <div style={{ padding: 32 }}>Checking STOWPOST node health...</div>;
  }

  if (!me.data) {
    return <AuthGate needsSetup={Boolean(health.data?.needs_setup)} onDone={() => refreshAll()} />;
  }

  const navItems: { id: Section; label: string; icon: ReactNode }[] = [
    { id: 'overview', label: 'Overview', icon: <LayoutDashboard size={16} /> },
    { id: 'files', label: 'Buckets & Files', icon: <FolderOpen size={16} /> },
    { id: 'media', label: 'Media Delivery', icon: <ImageIcon size={16} /> },
    { id: 'sites', label: 'Static Websites', icon: <Globe size={16} /> },
    { id: 'providers', label: 'Storage Providers', icon: <HardDrive size={16} /> },
    { id: 'sync', label: 'Sync & Jobs', icon: <RefreshCw size={16} /> },
    { id: 'keys', label: 'API Keys', icon: <KeyRound size={16} /> },
    { id: 'backups', label: 'Backups & Health', icon: <Archive size={16} /> },
  ];

  const activeBucketId = selectedBucket || buckets.data?.[0]?.id || '';

  return (
    <div className="layout">
      <aside className="sidebar" aria-label="Primary navigation">
        <StowpostLogo />
        <nav className="nav-list">
          {navItems.map((item) => (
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
              await apiFetch('/v1/auth/logout', { method: 'POST' });
              qc.clear();
              refreshAll();
            }}
          >
            <LogOut size={14} />
            <span>Sign Out</span>
          </button>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div>
            <h1 style={{ margin: 0, fontSize: 19 }}>
              {navItems.find((n) => n.id === section)?.label}
            </h1>
            <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
              {me.data.email} · {me.data.role} · Node v{health.data?.version}
            </div>
          </div>
          <div className="row-actions">
            {statusMsg && <span className="badge">{statusMsg}</span>}
            <button type="button" className="btn" onClick={() => refreshAll()}>
              <RefreshCw size={14} /> Refresh
            </button>
          </div>
        </header>

        {section === 'overview' && (
          <>
            <section className="grid-metrics" aria-label="Storage measurements">
              <div className="panel">
                <div className="metric-label">Stored Bytes</div>
                <div className="metric-value">{formatBytes(usage.data?.stored_bytes || 0)}</div>
              </div>
              <div className="panel">
                <div className="metric-label">Objects</div>
                <div className="metric-value">{usage.data?.object_count ?? 0}</div>
              </div>
              <div className="panel">
                <div className="metric-label">Temporary Objects</div>
                <div className="metric-value">{usage.data?.temp_object_count ?? 0}</div>
              </div>
              <div className="panel">
                <div className="metric-label">Static Sites</div>
                <div className="metric-value">{usage.data?.site_count ?? 0}</div>
              </div>
              <div className="panel">
                <div className="metric-label">Queued Jobs</div>
                <div className="metric-value">{usage.data?.queued_jobs ?? 0}</div>
              </div>
            </section>

            <div className="panel">
              <h2 style={{ margin: '0 0 10px', fontSize: 15 }}>Recent Activity</h2>
              {!activity.data?.length ? (
                <p style={{ color: 'var(--text-muted)' }}>No recorded audit activity yet.</p>
              ) : (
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
                        <td className="mono">{ev.created_at}</td>
                        <td>{ev.action}</td>
                        <td>{ev.resource_type}</td>
                        <td className="mono">{ev.resource_id}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </>
        )}

        {section === 'files' && (
          <>
            <div className="panel" style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  const fd = new FormData(e.currentTarget);
                  const name = String(fd.get('pname') || '');
                  const slug = name.toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-|-$/g, '');
                  await apiFetch('/v1/projects', { method: 'POST', body: JSON.stringify({ name, slug }) });
                  e.currentTarget.reset();
                  refreshAll();
                }}
                style={{ display: 'flex', gap: 8, alignItems: 'center' }}
              >
                <input name="pname" className="input" placeholder="New project name" required />
                <button className="btn" type="submit">Create Project</button>
              </form>

              {projects.data && projects.data.length > 0 && (
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    const fd = new FormData(e.currentTarget);
                    await apiFetch('/v1/buckets', {
                      method: 'POST',
                      body: JSON.stringify({
                        project_id: fd.get('project_id'),
                        name: fd.get('bname'),
                        visibility: fd.get('visibility'),
                      }),
                    });
                    e.currentTarget.reset();
                    refreshAll();
                  }}
                  style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}
                >
                  <select name="project_id" className="select">
                    {projects.data.map((p) => (
                      <option key={p.id} value={p.id}>{p.name}</option>
                    ))}
                  </select>
                  <input name="bname" className="input" placeholder="new-bucket-name" required />
                  <select name="visibility" className="select">
                    <option value="private">private</option>
                    <option value="public">public</option>
                  </select>
                  <button className="btn btn-primary" type="submit">Create Bucket</button>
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
                    {b.name} ({b.visibility})
                  </option>
                ))}
              </select>
              <input
                aria-label="Search objects"
                className="input"
                placeholder="Search object keys..."
                value={searchQ}
                onChange={(e) => setSearchQ(e.target.value)}
              />
              {activeBucketId && (
                <label className="btn btn-primary">
                  <Upload size={14} /> Upload Object
                  <input
                    type="file"
                    hidden
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) uploadMut.mutate({ bucketId: activeBucketId, file: f });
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
                    }}
                  />
                </label>
              )}
            </div>

            <div className="panel">
              {!objects.data?.items.length ? (
                <p style={{ color: 'var(--text-muted)' }}>No objects stored in this view yet.</p>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>Key</th>
                      <th>Type</th>
                      <th>Size</th>
                      <th>Class</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {objects.data.items.map((obj) => (
                      <tr key={obj.id}>
                        <td className="mono">{obj.object_key}</td>
                        <td>{obj.mime_type}</td>
                        <td>{formatBytes(obj.size_bytes)}</td>
                        <td><span className="badge">{obj.storage_class}</span></td>
                        <td className="row-actions">
                          <a className="btn" href={`/v1/objects/${obj.id}/download`}>Download</a>
                          {(obj.mime_type.startsWith('image/') || obj.mime_type.startsWith('video/')) && (
                            <button className="btn" onClick={() => setPreviewObject(obj)}>Preview</button>
                          )}
                          <button
                            className="btn"
                            onClick={async () => {
                              const s = await apiFetch<{ url: string }>('/v1/shares', {
                                method: 'POST',
                                body: JSON.stringify({ object_id: obj.id, expires_in_seconds: 900 }),
                              });
                              setStatusMsg(`Share URL: ${window.location.origin}${s.url}`);
                            }}
                          >
                            Share (15m)
                          </button>
                          <button
                            className="btn btn-danger"
                            onClick={async () => {
                              await apiFetch(`/v1/objects/${obj.id}`, { method: 'DELETE' });
                              refreshAll();
                            }}
                          >
                            Delete
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            {previewObject && (
              <div className="panel">
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 10 }}>
                  <strong>Preview: {previewObject.object_key}</strong>
                  <button className="btn" onClick={() => setPreviewObject(null)}>Close</button>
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

        {section === 'media' && (
          <div className="panel">
            <h2 style={{ margin: '0 0 10px', fontSize: 15 }}>Media Assets</h2>
            <p style={{ color: 'var(--text-muted)' }}>
              Images transform on demand via <code className="mono">/images/&#123;id&#125;?w=640&amp;format=webp</code>.
              Videos stream via HTTP Range (<code className="mono">/videos/&#123;id&#125;</code>) and support FFmpeg HLS generation.
            </p>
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
                        {o.mime_type.startsWith('image/') ? (
                          <a className="btn" target="_blank" rel="noreferrer" href={`/images/${o.id}?w=640&format=webp`}>
                            Open WebP (640px)
                          </a>
                        ) : (
                          <>
                            <a className="btn" target="_blank" rel="noreferrer" href={`/videos/${o.id}`}>
                              <Video size={14} /> Stream
                            </a>
                            <button
                              className="btn"
                              onClick={async () => {
                                await apiFetch(`/v1/videos/${o.id}/process`, { method: 'POST' });
                                setStatusMsg('HLS transcode job queued.');
                                refreshAll();
                              }}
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
        )}

        {section === 'sites' && (
          <>
            <div className="panel">
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  const fd = new FormData(e.currentTarget);
                  await apiFetch('/v1/sites', {
                    method: 'POST',
                    body: JSON.stringify({
                      project_id: fd.get('project_id'),
                      name: fd.get('sname'),
                      slug: fd.get('slug'),
                      spa_fallback: true,
                    }),
                  });
                  e.currentTarget.reset();
                  refreshAll();
                }}
                style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}
              >
                <select name="project_id" className="select" required>
                  {projects.data?.map((p) => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
                <input name="sname" className="input" placeholder="Site display name" required />
                <input name="slug" className="input" placeholder="site-slug" required />
                <button className="btn btn-primary" type="submit">Create Static Site</button>
              </form>
            </div>

            <div className="panel">
              <h2 style={{ margin: '0 0 10px', fontSize: 15 }}>Sites &amp; Deployments</h2>
              <table>
                <thead>
                  <tr>
                    <th>Slug</th>
                    <th>Name</th>
                    <th>Active Deployment</th>
                    <th>Deploy ZIP</th>
                  </tr>
                </thead>
                <tbody>
                  {sites.data?.map((s) => (
                    <tr key={s.id}>
                      <td className="mono">{s.slug}</td>
                      <td>{s.name}</td>
                      <td className="mono">{s.active_deployment_id || 'none'}</td>
                      <td className="row-actions">
                        <label className="btn btn-primary">
                          Deploy ZIP
                          <input
                            type="file"
                            accept=".zip"
                            hidden
                            onChange={async (e) => {
                              const f = e.target.files?.[0];
                              if (!f) return;
                              const fd = new FormData();
                              fd.append('file', f);
                              await apiFetch(`/v1/sites/${s.id}/deployments`, { method: 'POST', body: fd });
                              setStatusMsg(`Deployed ${s.slug}`);
                              refreshAll();
                            }}
                          />
                        </label>
                        {s.active_deployment_id && (
                          <a className="btn" target="_blank" rel="noreferrer" href={`/sites/${s.slug}/`}>
                            Open Site
                          </a>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="panel">
              <h2 style={{ margin: '0 0 10px', fontSize: 15 }}>Deployment History &amp; Rollback</h2>
              <table>
                <thead>
                  <tr>
                    <th>Version</th>
                    <th>Status</th>
                    <th>Files</th>
                    <th>Size</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {deployments.data?.map((d) => (
                    <tr key={d.id}>
                      <td>v{d.version_number}</td>
                      <td><span className="badge">{d.status}</span></td>
                      <td>{d.file_count}</td>
                      <td>{formatBytes(d.total_bytes)}</td>
                      <td>
                        {d.status !== 'active' && (
                          <button
                            className="btn"
                            onClick={async () => {
                              await apiFetch(`/v1/sites/${d.site_id}/rollback/${d.id}`, { method: 'POST' });
                              setStatusMsg(`Rolled back to v${d.version_number}`);
                              refreshAll();
                            }}
                          >
                            Rollback
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}

        {section === 'providers' && (
          <div className="panel">
            <h2 style={{ margin: '0 0 10px', fontSize: 15 }}>Configured Storage Providers</h2>
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Kind</th>
                  <th>Default Class</th>
                  <th>Health</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {providers.data?.map((p) => (
                  <tr key={p.id}>
                    <td>{p.name}</td>
                    <td>{p.kind}</td>
                    <td><span className="badge">{p.storage_class_default}</span></td>
                    <td>{p.health_status}</td>
                    <td>
                      <button
                        className="btn"
                        onClick={async () => {
                          const r = await apiFetch<{ status: string; detail: string }>(`/v1/providers/${p.id}/test`, { method: 'POST' });
                          setStatusMsg(`${p.name}: ${r.status} (${r.detail})`);
                          refreshAll();
                        }}
                      >
                        Test Health
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {section === 'sync' && (
          <>
            <div className="panel">
              <h2 style={{ margin: '0 0 10px', fontSize: 15 }}>Folder Sync Mappings</h2>
              {!syncMappings.data?.length ? (
                <p style={{ color: 'var(--text-muted)' }}>No folder sync mappings configured.</p>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>Local Path</th>
                      <th>Direction</th>
                      <th>Status</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {syncMappings.data.map((m) => (
                      <tr key={m.id}>
                        <td className="mono">{m.local_path}</td>
                        <td>{m.direction}</td>
                        <td>{m.status}</td>
                        <td>
                          <button
                            className="btn"
                            onClick={async () => {
                              await apiFetch(`/v1/sync/mappings/${m.id}/run`, { method: 'POST' });
                              refreshAll();
                            }}
                          >
                            Sync Now
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
            <div className="panel">
              <h2 style={{ margin: '0 0 10px', fontSize: 15 }}>Background Worker Queue</h2>
              <table>
                <thead>
                  <tr>
                    <th>Type</th>
                    <th>Status</th>
                    <th>Attempts</th>
                    <th>Created</th>
                  </tr>
                </thead>
                <tbody>
                  {jobs.data?.map((j) => (
                    <tr key={j.id}>
                      <td>{j.job_type}</td>
                      <td><span className="badge">{j.status}</span></td>
                      <td>{j.attempts}/{j.max_attempts}</td>
                      <td className="mono">{j.created_at}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}

        {section === 'keys' && (
          <div className="panel">
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                const fd = new FormData(e.currentTarget);
                const created = await apiFetch<{ api_key: string }>('/v1/auth/api-keys', {
                  method: 'POST',
                  body: JSON.stringify({ name: fd.get('name'), scopes: ['*'] }),
                });
                setStatusMsg(`New API Key (save once): ${created.api_key}`);
                e.currentTarget.reset();
                refreshAll();
              }}
              style={{ display: 'flex', gap: 8, marginBottom: 14 }}
            >
              <input name="name" className="input" placeholder="Key label (e.g. ci-deploy)" required />
              <button className="btn btn-primary" type="submit">Generate API Key</button>
            </form>
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Prefix</th>
                  <th>Status</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {keys.data?.map((k) => (
                  <tr key={k.id}>
                    <td>{k.name}</td>
                    <td className="mono">sp_live_{k.key_prefix}_...</td>
                    <td>{k.revoked_at ? 'revoked' : 'active'}</td>
                    <td>
                      {!k.revoked_at && (
                        <button
                          className="btn btn-danger"
                          onClick={async () => {
                            await apiFetch(`/v1/auth/api-keys/${k.id}`, { method: 'DELETE' });
                            refreshAll();
                          }}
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
        )}

        {section === 'backups' && (
          <div className="panel">
            <div className="row-actions" style={{ marginBottom: 14 }}>
              <button
                className="btn btn-primary"
                onClick={async () => {
                  await apiFetch('/v1/backups', { method: 'POST' });
                  setStatusMsg('Backup archive created.');
                  refreshAll();
                }}
              >
                <DbIcon size={14} /> Create Verified Snapshot
              </button>
              <button
                className="btn"
                onClick={async () => {
                  const res = await apiFetch<{ expired_objects: number }>('/v1/temp/gc', { method: 'POST' });
                  setStatusMsg(`GC cleaned ${res.expired_objects} expired temporary object(s).`);
                  refreshAll();
                }}
              >
                <Activity size={14} /> Run Temp GC
              </button>
            </div>
            <table>
              <thead>
                <tr>
                  <th>Backup Archive</th>
                  <th>Objects</th>
                  <th>Size</th>
                  <th>SHA-256</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {backups.data?.map((b) => (
                  <tr key={b.id}>
                    <td className="mono">{b.archive_path}</td>
                    <td>{b.object_count}</td>
                    <td>{formatBytes(b.size_bytes)}</td>
                    <td className="mono">{String(b.checksum_sha256).slice(0, 16)}...</td>
                    <td><span className="badge">{b.status}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </main>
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
