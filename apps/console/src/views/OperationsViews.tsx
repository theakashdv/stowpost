import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  Archive,
  CheckCircle2,
  Database as DbIcon,
  Download,
  Globe,
  HardDrive,
  KeyRound,
  Plus,
  RefreshCw,
  Scale,
  Send,
  ShieldCheck,
  Trash2,
} from 'lucide-react';
import { FormEvent, useEffect, useState } from 'react';
import {
  apiFetch,
  BackupRecord,
  Bucket,
  DeploymentRecord,
  DomainRecord,
  formatBytes,
  formatDate,
  getErrorMessage,
  HealthResp,
  ProcessingJob,
  Project,
  SiteRecord,
  StorageProvider,
  SyncConflict,
  SyncMapping,
  TelegramDialog,
  UsageResp,
} from '../api';

/* ── Storage Providers View ─────────────────────────────────────────── */

export function ProvidersView({
  providers,
  onStatus,
}: {
  providers: StorageProvider[];
  onStatus: (msg: string, isError?: boolean) => void;
}) {
  const qc = useQueryClient();
  const [name, setName] = useState('');
  const [kind, setKind] = useState<'local' | 's3' | 'r2' | 'telegram'>('local');
  const [storageClass, setStorageClass] = useState('WARM');

  const [rootDir, setRootDir] = useState('');

  const [endpointUrl, setEndpointUrl] = useState('');
  const [s3Bucket, setS3Bucket] = useState('');
  const [region, setRegion] = useState('us-east-1');
  const [accessKey, setAccessKey] = useState('');
  const [secretKey, setSecretKey] = useState('');

  const [apiId, setApiId] = useState('');
  const [apiHash, setApiHash] = useState('');
  const [sessionString, setSessionString] = useState('');
  const [phone, setPhone] = useState('');
  const [peerId, setPeerId] = useState('me');
  const [allowPublic, setAllowPublic] = useState(false);

  // Interactive OTP/2FA login & channel picker state (secrets stay server-side)
  const [tgAuthMode, setTgAuthMode] = useState<'otp' | 'manual'>('otp');
  const [tgChallengeId, setTgChallengeId] = useState<string | null>(null);
  const [tgOtpCode, setTgOtpCode] = useState('');
  const [tg2faPassword, setTg2faPassword] = useState('');
  const [tgNeeds2fa, setTgNeeds2fa] = useState(false);
  const [tgVerifiedUser, setTgVerifiedUser] = useState<string | null>(null);
  const [tgDialogs, setTgDialogs] = useState<TelegramDialog[]>([]);
  const [editingTgProviderId, setEditingTgProviderId] = useState<string | null>(null);
  const [editingDialogs, setEditingDialogs] = useState<TelegramDialog[]>([]);
  const [editingPeerId, setEditingPeerId] = useState('me');

  const sendOtpMut = useMutation({
    mutationFn: () =>
      apiFetch<{ challenge_id: string; phone: string; code_type: string }>('/v1/providers/telegram/auth/start', {
        method: 'POST',
        body: JSON.stringify({
          api_id: Number(apiId.trim()),
          api_hash: apiHash.trim(),
          phone: phone.trim(),
        }),
      }),
    onSuccess: (res) => {
      setTgChallengeId(res.challenge_id);
      setTgNeeds2fa(false);
      setTgVerifiedUser(null);
      setTgDialogs([]);
      onStatus(`Telegram login code sent to ${res.phone} (${res.code_type}).`);
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const verifyOtpMut = useMutation({
    mutationFn: () =>
      apiFetch<{
        status: 'password_required' | 'authorized';
        challenge_id: string;
        detail?: string;
        user?: { id: string; username?: string | null; first_name?: string | null; phone: string };
        dialogs?: TelegramDialog[];
      }>('/v1/providers/telegram/auth/verify', {
        method: 'POST',
        body: JSON.stringify({
          challenge_id: tgChallengeId,
          code: tgNeeds2fa ? undefined : tgOtpCode.trim(),
          password: tg2faPassword || undefined,
        }),
      }),
    onSuccess: (res) => {
      if (res.status === 'password_required') {
        setTgNeeds2fa(true);
        onStatus(res.detail || 'Two-step verification password required.');
        return;
      }
      setTgNeeds2fa(false);
      const label = res.user?.username ? `@${res.user.username}` : res.user?.first_name || res.user?.phone || 'authorized';
      setTgVerifiedUser(label);
      const dialogs = res.dialogs ?? [];
      setTgDialogs(dialogs);
      if (dialogs.length > 0 && peerId === 'me') {
        const firstChan = dialogs.find((d) => d.kind === 'channel') ?? dialogs[0];
        if (firstChan) setPeerId(firstChan.peer_id);
      }
      onStatus(`Telegram authenticated as ${label}. Select Saved Messages or a channel and save the provider.`);
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const loadChannelsMut = useMutation({
    mutationFn: async (provider: StorageProvider) => {
      const res = await apiFetch<{ current_peer_id: string; dialogs: TelegramDialog[] }>(
        `/v1/providers/${provider.id}/telegram/channels`
      );
      return { provider, res };
    },
    onSuccess: ({ provider, res }) => {
      setEditingTgProviderId(provider.id);
      setEditingDialogs(res.dialogs);
      setEditingPeerId(res.current_peer_id || 'me');
      onStatus(`Loaded ${res.dialogs.length} Telegram channel(s)/dialog(s) for ${provider.name}.`);
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const updateTgPeerMut = useMutation({
    mutationFn: (vars: { providerId: string; peerId: string }) =>
      apiFetch(`/v1/providers/${vars.providerId}`, {
        method: 'PATCH',
        body: JSON.stringify({ config: { peer_id: vars.peerId.trim() || 'me' } }),
      }),
    onSuccess: async () => {
      setEditingTgProviderId(null);
      onStatus('Telegram target channel/peer updated.');
      await qc.invalidateQueries({ queryKey: ['providers'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const deleteProviderMut = useMutation({
    mutationFn: (providerId: string) => apiFetch(`/v1/providers/${providerId}`, { method: 'DELETE' }),
    onSuccess: async () => {
      onStatus('Storage provider removed.');
      await qc.invalidateQueries({ queryKey: ['providers'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const createProviderMut = useMutation({
    mutationFn: async () => {
      const config: Record<string, unknown> = {};
      const secrets: Record<string, unknown> = {};
      let telegramAuthChallengeId: string | undefined;

      if (kind === 'local') {
        if (rootDir.trim()) config.root_dir = rootDir.trim();
      } else if (kind === 's3' || kind === 'r2') {
        config.endpoint_url = endpointUrl.trim();
        config.bucket = s3Bucket.trim();
        config.region = region.trim() || 'us-east-1';
        config.path_style = kind === 's3';
        if (accessKey.trim()) secrets.access_key = accessKey.trim();
        if (secretKey.trim()) secrets.secret_key = secretKey.trim();
      } else if (kind === 'telegram') {
        config.peer_id = peerId.trim() || 'me';
        config.allow_public_serving = allowPublic;
        if (tgAuthMode === 'otp' && tgVerifiedUser && tgChallengeId) {
          telegramAuthChallengeId = tgChallengeId;
        } else {
          if (apiId.trim()) config.api_id = Number(apiId.trim());
          if (phone.trim()) config.phone = phone.trim();
          if (apiHash.trim()) secrets.api_hash = apiHash.trim();
          if (sessionString.trim()) secrets.session_string = sessionString.trim();
        }
      }

      return apiFetch<{ id: string; name: string }>('/v1/providers', {
        method: 'POST',
        body: JSON.stringify({
          name: name.trim(),
          kind,
          storage_class_default: storageClass,
          config,
          secrets,
          telegram_auth_challenge_id: telegramAuthChallengeId,
        }),
      });
    },
    onSuccess: async (created) => {
      setName('');
      setRootDir('');
      setEndpointUrl('');
      setS3Bucket('');
      setAccessKey('');
      setSecretKey('');
      setApiId('');
      setApiHash('');
      setSessionString('');
      setPhone('');
      setTgChallengeId(null);
      setTgOtpCode('');
      setTg2faPassword('');
      setTgNeeds2fa(false);
      setTgVerifiedUser(null);
      setTgDialogs([]);
      onStatus(`Provider "${created.name}" created.`);
      await qc.invalidateQueries({ queryKey: ['providers'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const testHealthMut = useMutation({
    mutationFn: async (provider: StorageProvider) => {
      const r = await apiFetch<{
        status: string;
        detail: string;
        latency_ms: number;
      }>(`/v1/providers/${provider.id}/test`, { method: 'POST' });
      return { provider, r };
    },
    onSuccess: async ({ provider, r }) => {
      onStatus(
        `${provider.name}: ${r.status} (${r.detail}, ${Number(r.latency_ms || 0).toFixed(1)} ms)`,
        r.status === 'unavailable'
      );
      await qc.invalidateQueries({ queryKey: ['providers'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    createProviderMut.mutate();
  };

  return (
    <>
      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">Add Storage Provider</h2>
        </div>
        <form onSubmit={handleSubmit} style={{ display: 'grid', gap: 12 }}>
          <div className="form-grid">
            <label className="field">
              <span className="metric-label">Name</span>
              <input
                className="input"
                placeholder="e.g. cold-s3-archive"
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span className="metric-label">Provider Kind</span>
              <select
                className="select"
                value={kind}
                onChange={(e) => setKind(e.target.value as 'local' | 's3' | 'r2' | 'telegram')}
              >
                <option value="local">Local Filesystem</option>
                <option value="s3">S3 Compatible</option>
                <option value="r2">Cloudflare R2</option>
                <option value="telegram">Telegram MTProto</option>
              </select>
            </label>
            <label className="field">
              <span className="metric-label">Default Storage Class</span>
              <select className="select" value={storageClass} onChange={(e) => setStorageClass(e.target.value)}>
                <option value="HOT">HOT</option>
                <option value="WARM">WARM</option>
                <option value="COLD">COLD</option>
                <option value="TEMP">TEMP</option>
                <option value="PRIVATE">PRIVATE</option>
                <option value="BACKUP">BACKUP</option>
              </select>
            </label>
          </div>

          {kind === 'local' && (
            <div className="form-grid">
              <label className="field">
                <span className="metric-label">Root Directory (Optional, Admin Only)</span>
                <input
                  className="input mono"
                  placeholder="Leave blank for workspace managed path"
                  value={rootDir}
                  onChange={(e) => setRootDir(e.target.value)}
                />
              </label>
            </div>
          )}

          {(kind === 's3' || kind === 'r2') && (
            <div className="form-grid">
              <label className="field">
                <span className="metric-label">Endpoint URL</span>
                <input
                  className="input mono"
                  placeholder="https://s3.example.com"
                  value={endpointUrl}
                  onChange={(e) => setEndpointUrl(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span className="metric-label">Bucket</span>
                <input
                  className="input mono"
                  placeholder="stowpost-blobs"
                  value={s3Bucket}
                  onChange={(e) => setS3Bucket(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span className="metric-label">Region</span>
                <input className="input mono" value={region} onChange={(e) => setRegion(e.target.value)} />
              </label>
              <label className="field">
                <span className="metric-label">Access Key</span>
                <input className="input mono" value={accessKey} onChange={(e) => setAccessKey(e.target.value)} />
              </label>
              <label className="field">
                <span className="metric-label">Secret Key</span>
                <input
                  className="input mono"
                  type="password"
                  value={secretKey}
                  onChange={(e) => setSecretKey(e.target.value)}
                />
              </label>
            </div>
          )}

          {kind === 'telegram' && (
            <div style={{ display: 'grid', gap: 10, padding: 10, border: '1px solid var(--border)', borderRadius: 6 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                <span className="muted" style={{ fontSize: 12 }}>
                  Connect your Telegram account (credentials stay encrypted server-side; up to 2,000,000,000 bytes/object). Get API ID &amp; Hash from{' '}
                  <a href="https://my.telegram.org/apps" target="_blank" rel="noreferrer">my.telegram.org/apps</a>.
                </span>
                <div className="row-actions">
                  <button
                    type="button"
                    className={`btn btn-sm ${tgAuthMode === 'otp' ? 'btn-primary' : ''}`}
                    onClick={() => setTgAuthMode('otp')}
                  >
                    OTP Login + Channel Picker
                  </button>
                  <button
                    type="button"
                    className={`btn btn-sm ${tgAuthMode === 'manual' ? 'btn-primary' : ''}`}
                    onClick={() => setTgAuthMode('manual')}
                  >
                    Manual Session String
                  </button>
                </div>
              </div>

              {tgAuthMode === 'otp' ? (
                <>
                  <div className="form-grid">
                    <label className="field">
                      <span className="metric-label">API ID</span>
                      <input className="input mono" placeholder="12345678" value={apiId} onChange={(e) => setApiId(e.target.value)} />
                    </label>
                    <label className="field">
                      <span className="metric-label">API Hash</span>
                      <input
                        className="input mono"
                        type="password"
                        placeholder="32-char api_hash"
                        value={apiHash}
                        onChange={(e) => setApiHash(e.target.value)}
                      />
                    </label>
                    <label className="field">
                      <span className="metric-label">Phone (E.164 International)</span>
                      <input className="input mono" placeholder="+919876543210" value={phone} onChange={(e) => setPhone(e.target.value)} />
                    </label>
                    <div style={{ display: 'flex', alignItems: 'flex-end' }}>
                      <button
                        type="button"
                        className="btn"
                        disabled={sendOtpMut.isPending || !apiId.trim() || !apiHash.trim() || !phone.trim()}
                        onClick={() => sendOtpMut.mutate()}
                      >
                        <Send size={13} /> {sendOtpMut.isPending ? 'Sending...' : 'Send Login Code'}
                      </button>
                    </div>
                  </div>

                  {tgChallengeId && !tgVerifiedUser && (
                    <div className="form-grid">
                      {!tgNeeds2fa ? (
                        <label className="field">
                          <span className="metric-label">Telegram Login Code</span>
                          <input
                            className="input mono"
                            placeholder="12345"
                            value={tgOtpCode}
                            onChange={(e) => setTgOtpCode(e.target.value)}
                          />
                        </label>
                      ) : (
                        <label className="field">
                          <span className="metric-label">2FA Cloud Password</span>
                          <input
                            className="input mono"
                            type="password"
                            value={tg2faPassword}
                            onChange={(e) => setTg2faPassword(e.target.value)}
                          />
                        </label>
                      )}
                      <div style={{ display: 'flex', alignItems: 'flex-end' }}>
                        <button
                          type="button"
                          className="btn btn-primary"
                          disabled={verifyOtpMut.isPending || (!tgNeeds2fa ? !tgOtpCode.trim() : !tg2faPassword)}
                          onClick={() => verifyOtpMut.mutate()}
                        >
                          <KeyRound size={13} /> {verifyOtpMut.isPending ? 'Verifying...' : tgNeeds2fa ? 'Unlock 2FA' : 'Verify Code'}
                        </button>
                      </div>
                    </div>
                  )}

                  {tgVerifiedUser && (
                    <div className="form-grid">
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
                        <span className="badge badge-ok">Verified: {tgVerifiedUser}</span>
                      </div>
                      <label className="field">
                        <span className="metric-label">Select Channel / Chat</span>
                        <select className="select mono" value={peerId} onChange={(e) => setPeerId(e.target.value)}>
                          {tgDialogs.map((d) => (
                            <option key={d.peer_id} value={d.peer_id}>
                              {d.title} ({d.peer_id})
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="field">
                        <span className="metric-label">Peer / Channel ID Override</span>
                        <input className="input mono" placeholder="-1005754293758 or me" value={peerId} onChange={(e) => setPeerId(e.target.value)} />
                      </label>
                    </div>
                  )}
                </>
              ) : (
                <div className="form-grid">
                  <label className="field">
                    <span className="metric-label">API ID</span>
                    <input className="input mono" value={apiId} onChange={(e) => setApiId(e.target.value)} />
                  </label>
                  <label className="field">
                    <span className="metric-label">API Hash</span>
                    <input
                      className="input mono"
                      type="password"
                      value={apiHash}
                      onChange={(e) => setApiHash(e.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span className="metric-label">Phone (E.164, Optional)</span>
                    <input className="input mono" placeholder="+15551234567" value={phone} onChange={(e) => setPhone(e.target.value)} />
                  </label>
                  <label className="field">
                    <span className="metric-label">Peer / Channel ID</span>
                    <input className="input mono" placeholder="-1005754293758 or me" value={peerId} onChange={(e) => setPeerId(e.target.value)} />
                  </label>
                  <label className="field">
                    <span className="metric-label">Session String</span>
                    <input
                      className="input mono"
                      type="password"
                      value={sessionString}
                      onChange={(e) => setSessionString(e.target.value)}
                    />
                  </label>
                </div>
              )}

              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <input type="checkbox" checked={allowPublic} onChange={(e) => setAllowPublic(e.target.checked)} />
                <span>Allow public serving (disabled by default per Telegram Terms)</span>
              </label>
            </div>
          )}

          <div>
            <button type="submit" className="btn btn-primary" disabled={createProviderMut.isPending}>
              <Plus size={14} /> {createProviderMut.isPending ? 'Creating...' : 'Create Provider'}
            </button>
          </div>
        </form>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">
            <HardDrive size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
            Configured Storage Providers ({providers.length})
          </h2>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Kind</th>
                <th>Default Class</th>
                <th>Health</th>
                <th>Detail</th>
                <th>Last Checked</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {providers.map((p) => (
                <tr key={p.id}>
                  <td>
                    <strong>{p.name}</strong>
                    <div className="mono muted">
                      {p.id.slice(0, 8)}
                      {p.kind === 'telegram' && p.config?.peer_id ? ` · peer: ${String(p.config.peer_id)}` : ''}
                    </div>
                  </td>
                  <td className="mono">{p.kind}</td>
                  <td><span className="badge badge-cobalt">{p.storage_class_default}</span></td>
                  <td>
                    <span
                      className={`badge ${
                        p.health_status === 'ok' || p.health_status === 'healthy'
                          ? 'badge-ok'
                          : p.health_status === 'unavailable'
                          ? 'badge-danger'
                          : 'badge-warn'
                      }`}
                    >
                      {p.health_status}
                    </span>
                  </td>
                  <td className="muted">{p.health_detail || '—'}</td>
                  <td className="mono">{formatDate(p.last_checked_at)}</td>
                  <td className="row-actions">
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={testHealthMut.isPending}
                      onClick={() => testHealthMut.mutate(p)}
                    >
                      Test Health
                    </button>
                    {p.kind === 'telegram' && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={loadChannelsMut.isPending}
                        onClick={() => loadChannelsMut.mutate(p)}
                      >
                        Pick Channel
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn btn-sm btn-danger"
                      disabled={deleteProviderMut.isPending}
                      onClick={() => deleteProviderMut.mutate(p.id)}
                      aria-label={`Remove provider ${p.name}`}
                    >
                      <Trash2 size={12} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {editingTgProviderId && (
          <div style={{ marginTop: 12, padding: 10, border: '1px solid var(--border)', borderRadius: 6, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <span className="metric-label">Switch Telegram Channel / Peer:</span>
            <select className="select mono" value={editingPeerId} onChange={(e) => setEditingPeerId(e.target.value)}>
              {editingDialogs.map((d) => (
                <option key={d.peer_id} value={d.peer_id}>
                  {d.title} ({d.peer_id})
                </option>
              ))}
            </select>
            <input className="input mono" value={editingPeerId} onChange={(e) => setEditingPeerId(e.target.value)} placeholder="-1005754293758 or me" />
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={updateTgPeerMut.isPending}
              onClick={() => updateTgPeerMut.mutate({ providerId: editingTgProviderId, peerId: editingPeerId })}
            >
              Save Channel
            </button>
            <button type="button" className="btn btn-sm" onClick={() => setEditingTgProviderId(null)}>
              Cancel
            </button>
          </div>
        )}
      </div>
    </>
  );
}

/* ── Static Websites & Custom Domains View ──────────────────────────── */

export function SitesDomainsView({
  projects,
  sites,
  deployments,
  onStatus,
  onRefreshAll,
}: {
  projects: Project[];
  sites: SiteRecord[];
  deployments: DeploymentRecord[];
  onStatus: (msg: string, isError?: boolean) => void;
  onRefreshAll: () => void;
}) {
  const qc = useQueryClient();
  const [domainSiteId, setDomainSiteId] = useState('');
  const [hostname, setHostname] = useState('');
  const [verifyTokens, setVerifyTokens] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!domainSiteId && sites.length > 0) {
      setDomainSiteId(sites[0].id);
    }
  }, [sites, domainSiteId]);

  const domainsQuery = useQuery({
    queryKey: ['domains'],
    queryFn: () => apiFetch<DomainRecord[]>('/v1/domains'),
    retry: false,
  });

  const createSiteMut = useMutation({
    mutationFn: async (vars: { project_id: string; name: string; slug: string }) =>
      apiFetch<SiteRecord>('/v1/sites', {
        method: 'POST',
        body: JSON.stringify({ ...vars, spa_fallback: true }),
      }),
    onSuccess: (created) => {
      onStatus(`Static site "${created.slug}" created.`);
      onRefreshAll();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const deployMut = useMutation({
    mutationFn: async (vars: { siteId: string; slug: string; file: File }) => {
      const fd = new FormData();
      fd.append('file', vars.file);
      await apiFetch(`/v1/sites/${vars.siteId}/deployments`, { method: 'POST', body: fd });
      return vars.slug;
    },
    onSuccess: (slug) => {
      onStatus(`Deployed ${slug}.`);
      onRefreshAll();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const rollbackMut = useMutation({
    mutationFn: async (dep: DeploymentRecord) => {
      await apiFetch(`/v1/sites/${dep.site_id}/rollback/${dep.id}`, { method: 'POST' });
      return dep.version_number;
    },
    onSuccess: (ver) => {
      onStatus(`Rolled back to v${ver}.`);
      onRefreshAll();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const addDomainMut = useMutation({
    mutationFn: async () =>
      apiFetch<DomainRecord>(`/v1/sites/${domainSiteId}/domains`, {
        method: 'POST',
        body: JSON.stringify({ hostname: hostname.trim() }),
      }),
    onSuccess: async (created) => {
      setHostname('');
      onStatus(`Added domain "${created.hostname}".`);
      await qc.invalidateQueries({ queryKey: ['domains'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const verifyDomainMut = useMutation({
    mutationFn: async (vars: { domainId: string; token?: string }) =>
      apiFetch<DomainRecord>(`/v1/domains/${vars.domainId}/verify`, {
        method: 'POST',
        body: JSON.stringify({ token: vars.token || null }),
      }),
    onSuccess: async (d) => {
      onStatus(`Domain "${d.hostname}" verified.`);
      await qc.invalidateQueries({ queryKey: ['domains'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const domains = domainsQuery.data ?? [];
  const siteMap = new Map(sites.map((s) => [s.id, s]));

  return (
    <>
      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">Create Static Site</h2>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const fd = new FormData(e.currentTarget);
            createSiteMut.mutate({
              project_id: String(fd.get('project_id') || ''),
              name: String(fd.get('sname') || ''),
              slug: String(fd.get('slug') || ''),
            });
            e.currentTarget.reset();
          }}
          style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}
        >
          <select name="project_id" className="select" aria-label="Project" required>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>{p.name}</option>
            ))}
          </select>
          <input name="sname" className="input" placeholder="Site display name" required />
          <input name="slug" className="input mono" placeholder="site-slug" required />
          <button className="btn btn-primary" type="submit" disabled={createSiteMut.isPending || projects.length === 0}>
            Create Static Site
          </button>
        </form>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">
            <Globe size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
            Sites &amp; Deployments ({sites.length})
          </h2>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Slug</th>
                <th>Name</th>
                <th>Active Deployment</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {sites.map((s) => (
                <tr key={s.id}>
                  <td className="mono">{s.slug}</td>
                  <td>{s.name}</td>
                  <td className="mono">{s.active_deployment_id || 'none'}</td>
                  <td className="row-actions">
                    <label className="btn btn-primary btn-sm">
                      Deploy ZIP
                      <input
                        type="file"
                        accept=".zip"
                        hidden
                        onChange={(e) => {
                          const f = e.target.files?.[0];
                          if (f) deployMut.mutate({ siteId: s.id, slug: s.slug, file: f });
                          e.target.value = '';
                        }}
                      />
                    </label>
                    {s.active_deployment_id && (
                      <a className="btn btn-sm" target="_blank" rel="noreferrer" href={`/sites/${s.slug}/`}>
                        Open Site
                      </a>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="split-grid">
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Custom Domains ({domains.length})</h2>
          </div>

          {sites.length > 0 && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!domainSiteId || !hostname.trim()) return;
                addDomainMut.mutate();
              }}
              style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 14 }}
            >
              <select
                className="select"
                aria-label="Target static site"
                value={domainSiteId}
                onChange={(e) => setDomainSiteId(e.target.value)}
              >
                {sites.map((s) => (
                  <option key={s.id} value={s.id}>{s.slug}</option>
                ))}
              </select>
              <input
                className="input mono"
                placeholder="docs.example.com"
                value={hostname}
                onChange={(e) => setHostname(e.target.value)}
                required
                style={{ flex: 1, minWidth: 160 }}
              />
              <button type="submit" className="btn btn-primary" disabled={addDomainMut.isPending}>
                <Plus size={14} /> Add Domain
              </button>
            </form>
          )}

          {domainsQuery.isError ? (
            <div className="banner banner-error" role="alert">
              {getErrorMessage(domainsQuery.error)}
            </div>
          ) : domains.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>No custom domains attached yet.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Hostname</th>
                    <th>Site</th>
                    <th>Status</th>
                    <th>Verify</th>
                  </tr>
                </thead>
                <tbody>
                  {domains.map((d) => {
                    const verified = Boolean(d.verified_at) || d.status === 'verified';
                    const site = siteMap.get(d.site_id);
                    return (
                      <tr key={d.id}>
                        <td>
                          <strong className="mono">{d.hostname}</strong>
                          {d.verification_token && (
                            <div className="mono muted" style={{ fontSize: 11 }}>
                              token: {d.verification_token}
                            </div>
                          )}
                        </td>
                        <td className="mono">{site?.slug || d.site_id.slice(0, 8)}</td>
                        <td>
                          <span className={`badge ${verified ? 'badge-ok' : 'badge-warn'}`}>
                            {verified ? 'verified' : d.status || 'pending'}
                          </span>
                        </td>
                        <td>
                          {!verified && (
                            <div className="row-actions">
                              <input
                                className="input mono"
                                placeholder={d.verification_token || 'Verification token'}
                                value={verifyTokens[d.id] ?? d.verification_token ?? ''}
                                onChange={(e) =>
                                  setVerifyTokens((m) => ({ ...m, [d.id]: e.target.value }))
                                }
                                style={{ width: 140, padding: '4px 8px', minHeight: 28, fontSize: 12 }}
                              />
                              <button
                                type="button"
                                className="btn btn-sm"
                                disabled={verifyDomainMut.isPending}
                                onClick={() =>
                                  verifyDomainMut.mutate({
                                    domainId: d.id,
                                    token: verifyTokens[d.id] ?? d.verification_token,
                                  })
                                }
                              >
                                <CheckCircle2 size={12} /> Verify
                              </button>
                            </div>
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

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Deployment History &amp; Rollback</h2>
          </div>
          <div className="table-wrap">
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
                {deployments.map((d) => (
                  <tr key={d.id}>
                    <td>v{d.version_number}</td>
                    <td><span className={`badge ${d.status === 'active' ? 'badge-ok' : ''}`}>{d.status}</span></td>
                    <td>{d.file_count}</td>
                    <td>{formatBytes(d.total_bytes)}</td>
                    <td>
                      {d.status !== 'active' && (
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={rollbackMut.isPending}
                          onClick={() => rollbackMut.mutate(d)}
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
        </div>
      </div>
    </>
  );
}

/* ── Sync, Conflicts & Background Jobs View ─────────────────────────── */

export function SyncView({
  buckets,
  syncMappings,
  jobs,
  onStatus,
  onRefreshAll,
}: {
  buckets: Bucket[];
  syncMappings: SyncMapping[];
  jobs: ProcessingJob[];
  onStatus: (msg: string, isError?: boolean) => void;
  onRefreshAll: () => void;
}) {
  const qc = useQueryClient();
  const [bucketId, setBucketId] = useState('');
  const [localPath, setLocalPath] = useState('');
  const [remotePrefix, setRemotePrefix] = useState('');
  const [direction, setDirection] = useState('bidirectional');
  const [exclusions, setExclusions] = useState('.git,node_modules');

  useEffect(() => {
    if (!bucketId && buckets.length > 0) {
      setBucketId(buckets[0].id);
    }
  }, [buckets, bucketId]);

  const conflictsQuery = useQuery({
    queryKey: ['sync-conflicts'],
    queryFn: () => apiFetch<SyncConflict[]>('/v1/sync/conflicts'),
    retry: false,
  });

  const createMappingMut = useMutation({
    mutationFn: async () =>
      apiFetch<SyncMapping>('/v1/sync/mappings', {
        method: 'POST',
        body: JSON.stringify({
          bucket_id: bucketId,
          local_path: localPath.trim(),
          remote_prefix: remotePrefix.trim(),
          direction,
          exclusions: exclusions
            .split(',')
            .map((s) => s.trim())
            .filter(Boolean),
        }),
      }),
    onSuccess: async () => {
      setLocalPath('');
      setRemotePrefix('');
      onStatus('Sync mapping created.');
      await qc.invalidateQueries({ queryKey: ['sync-mappings'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const runSyncMut = useMutation({
    mutationFn: async (vars: { mappingId: string; dryRun: boolean }) =>
      apiFetch(`/v1/sync/mappings/${vars.mappingId}/run?dry_run=${vars.dryRun ? 'true' : 'false'}`, {
        method: 'POST',
      }),
    onSuccess: async (_, vars) => {
      onStatus(vars.dryRun ? 'Sync dry-run completed.' : 'Sync execution completed.');
      onRefreshAll();
      await qc.invalidateQueries({ queryKey: ['sync-conflicts'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const resolveConflictMut = useMutation({
    mutationFn: async (vars: { conflictId: string; resolution: string }) =>
      apiFetch(`/v1/sync/conflicts/${vars.conflictId}/resolve`, {
        method: 'POST',
        body: JSON.stringify({ resolution: vars.resolution }),
      }),
    onSuccess: async (_, vars) => {
      onStatus(`Conflict resolved (${vars.resolution}).`);
      await qc.invalidateQueries({ queryKey: ['sync-conflicts'] });
      onRefreshAll();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const conflicts = conflictsQuery.data ?? [];

  return (
    <>
      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">Create Folder Sync Mapping</h2>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!bucketId || !localPath.trim()) return;
            createMappingMut.mutate();
          }}
          className="form-grid"
        >
          <label className="field">
            <span className="metric-label">Bucket</span>
            <select className="select" value={bucketId} onChange={(e) => setBucketId(e.target.value)} required>
              {buckets.map((b) => (
                <option key={b.id} value={b.id}>{b.name}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span className="metric-label">Local Path</span>
            <input
              className="input mono"
              placeholder="/data/sync-folder"
              value={localPath}
              onChange={(e) => setLocalPath(e.target.value)}
              required
            />
          </label>
          <label className="field">
            <span className="metric-label">Remote Prefix</span>
            <input
              className="input mono"
              placeholder="docs/"
              value={remotePrefix}
              onChange={(e) => setRemotePrefix(e.target.value)}
            />
          </label>
          <label className="field">
            <span className="metric-label">Direction</span>
            <select className="select" value={direction} onChange={(e) => setDirection(e.target.value)}>
              <option value="bidirectional">bidirectional</option>
              <option value="upload">upload</option>
              <option value="download">download</option>
            </select>
          </label>
          <label className="field">
            <span className="metric-label">Exclusions (comma-sep)</span>
            <input
              className="input mono"
              value={exclusions}
              onChange={(e) => setExclusions(e.target.value)}
            />
          </label>
          <div>
            <button type="submit" className="btn btn-primary" disabled={createMappingMut.isPending || buckets.length === 0}>
              <Plus size={14} /> {createMappingMut.isPending ? 'Creating...' : 'Add Mapping'}
            </button>
          </div>
        </form>
      </div>

      <div className="split-grid">
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Folder Sync Mappings ({syncMappings.length})</h2>
          </div>
          {!syncMappings.length ? (
            <p className="muted" style={{ margin: 0 }}>No folder sync mappings configured.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Local Path</th>
                    <th>Direction</th>
                    <th>Status</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {syncMappings.map((m) => (
                    <tr key={m.id}>
                      <td>
                        <div className="mono">{m.local_path}</div>
                        {m.remote_prefix && <div className="mono muted">prefix: {m.remote_prefix}</div>}
                      </td>
                      <td>{m.direction}</td>
                      <td><span className="badge">{m.status}</span></td>
                      <td className="row-actions">
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          disabled={runSyncMut.isPending}
                          onClick={() => runSyncMut.mutate({ mappingId: m.id, dryRun: false })}
                        >
                          <RefreshCw size={12} /> Sync Now
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={runSyncMut.isPending}
                          onClick={() => runSyncMut.mutate({ mappingId: m.id, dryRun: true })}
                        >
                          Dry Run
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Sync Conflicts ({conflicts.length})</h2>
          </div>
          {conflictsQuery.isError ? (
            <div className="banner banner-error" role="alert">
              {getErrorMessage(conflictsQuery.error)}
            </div>
          ) : conflicts.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>No unresolved sync conflicts.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Key / Path</th>
                    <th>Reason</th>
                    <th>Resolve</th>
                  </tr>
                </thead>
                <tbody>
                  {conflicts.map((c) => (
                    <tr key={c.id}>
                      <td className="mono">{c.object_key || c.local_path || c.id}</td>
                      <td>{c.reason || 'diverged'}</td>
                      <td className="row-actions">
                        {(['keep_local', 'keep_remote', 'keep_both', 'skip'] as const).map((res) => (
                          <button
                            key={res}
                            type="button"
                            className="btn btn-sm"
                            disabled={resolveConflictMut.isPending}
                            onClick={() => resolveConflictMut.mutate({ conflictId: c.id, resolution: res })}
                          >
                            {res}
                          </button>
                        ))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">Background Worker Queue ({jobs.length})</h2>
        </div>
        <div className="table-wrap">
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
              {jobs.map((j) => (
                <tr key={j.id}>
                  <td className="mono">{j.job_type}</td>
                  <td>
                    <span
                      className={`badge ${
                        j.status === 'completed'
                          ? 'badge-ok'
                          : j.status === 'failed'
                          ? 'badge-danger'
                          : 'badge-cobalt'
                      }`}
                    >
                      {j.status}
                    </span>
                  </td>
                  <td className="mono">{j.attempts}/{j.max_attempts}</td>
                  <td className="mono">{formatDate(j.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

/* ── Backups & Diagnostics View ─────────────────────────────────────── */

export function BackupsDiagnosticsView({
  health,
  usage,
  backups,
  role,
  onStatus,
  onRefreshAll,
}: {
  health?: HealthResp;
  usage?: UsageResp;
  backups: BackupRecord[];
  role: string;
  onStatus: (msg: string, isError?: boolean) => void;
  onRefreshAll: () => void;
}) {
  const [archivePath, setArchivePath] = useState('');
  const [targetDir, setTargetDir] = useState('');
  const [exportBusy, setExportBusy] = useState(false);

  const backupMut = useMutation({
    mutationFn: () => apiFetch('/v1/backups', { method: 'POST' }),
    onSuccess: () => {
      onStatus('Backup archive created.');
      onRefreshAll();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const gcMut = useMutation({
    mutationFn: () => apiFetch<{ expired_objects: number }>('/v1/temp/gc', { method: 'POST' }),
    onSuccess: (res) => {
      onStatus(`GC cleaned ${res.expired_objects} expired temporary object(s).`);
      onRefreshAll();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const reconcileMut = useMutation({
    mutationFn: () =>
      apiFetch<{ used_bytes?: number; reconciled_bytes?: number }>('/v1/workspaces/reconcile-quota', {
        method: 'POST',
      }),
    onSuccess: (res) => {
      const val = res.used_bytes ?? res.reconciled_bytes;
      onStatus(
        val !== undefined
          ? `Quota reconciled: ${formatBytes(val)} used.`
          : 'Workspace quota reconciled.'
      );
      onRefreshAll();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const restoreVerifyMut = useMutation({
    mutationFn: () =>
      apiFetch('/v1/backups/restore-verify', {
        method: 'POST',
        body: JSON.stringify({ archive_path: archivePath.trim(), target_dir: targetDir.trim() }),
      }),
    onSuccess: () => {
      onStatus('Backup archive verified and restored into isolated directory.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const handleExportPortability = async () => {
    setExportBusy(true);
    try {
      const res = await fetch('/v1/portability/export', { credentials: 'include' });
      if (!res.ok) {
        const txt = await res.text().catch(() => '');
        let msg = `${res.status} ${res.statusText}`;
        if (txt) {
          try {
            const parsed = JSON.parse(txt) as { detail?: string };
            if (parsed.detail) msg = parsed.detail;
          } catch {
            msg = txt;
          }
        }
        throw new Error(msg);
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
      onStatus('Portability export downloaded.');
    } catch (err) {
      onStatus(getErrorMessage(err), true);
    } finally {
      setExportBusy(false);
    }
  };

  return (
    <>
      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">
            <ShieldCheck size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
            Node Diagnostics &amp; Quota Health
          </h2>
        </div>
        <div className="grid-metrics" style={{ marginBottom: 12 }}>
          <div className="subpanel">
            <div className="metric-label">Node Status</div>
            <div className="metric-value" style={{ fontSize: 18 }}>
              <span className={`badge ${health?.status === 'ok' ? 'badge-ok' : 'badge-warn'}`}>
                {health?.status || 'unknown'}
              </span>
            </div>
            <div className="metric-sub mono">v{health?.version || '—'}</div>
          </div>
          <div className="subpanel">
            <div className="metric-label">Metadata DB</div>
            <div className="metric-value" style={{ fontSize: 18 }}>{health?.database || '—'}</div>
          </div>
          <div className="subpanel">
            <div className="metric-label">FFmpeg Pipeline</div>
            <div className="metric-value" style={{ fontSize: 18 }}>
              <span className={`badge ${health?.ffmpeg_available ? 'badge-ok' : 'badge-warn'}`}>
                {health?.ffmpeg_available ? 'available' : 'unavailable'}
              </span>
            </div>
          </div>
          <div className="subpanel">
            <div className="metric-label">Workspace Quota</div>
            <div className="metric-value" style={{ fontSize: 18 }}>
              {formatBytes(usage?.used_bytes || 0)}
            </div>
            <div className="metric-sub">
              Limit: {usage?.quota_bytes ? formatBytes(usage.quota_bytes) : 'Unlimited'}
            </div>
          </div>
        </div>

        <div className="row-actions">
          <button
            type="button"
            className="btn btn-primary"
            disabled={backupMut.isPending}
            onClick={() => backupMut.mutate()}
          >
            <DbIcon size={14} /> {backupMut.isPending ? 'Creating...' : 'Create Verified Snapshot'}
          </button>
          <button
            type="button"
            className="btn"
            disabled={gcMut.isPending}
            onClick={() => gcMut.mutate()}
          >
            <Activity size={14} /> {gcMut.isPending ? 'Running GC...' : 'Run Temp GC'}
          </button>
          <button
            type="button"
            className="btn"
            disabled={reconcileMut.isPending}
            onClick={() => reconcileMut.mutate()}
          >
            <Scale size={14} /> {reconcileMut.isPending ? 'Reconciling...' : 'Reconcile Quota'}
          </button>
          <button
            type="button"
            className="btn"
            disabled={exportBusy}
            onClick={handleExportPortability}
          >
            <Download size={14} /> {exportBusy ? 'Exporting...' : 'Export Portability Bundle'}
          </button>
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">
            <Archive size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
            Backup Archives ({backups.length})
          </h2>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Backup Archive</th>
                <th>Objects</th>
                <th>Size</th>
                <th>SHA-256</th>
                <th>Status</th>
                <th>Created</th>
              </tr>
            </thead>
            <tbody>
              {backups.map((b) => (
                <tr key={b.id}>
                  <td className="mono">{b.archive_path}</td>
                  <td>{b.object_count}</td>
                  <td>{formatBytes(b.size_bytes)}</td>
                  <td className="mono">{String(b.checksum_sha256).slice(0, 16)}…</td>
                  <td><span className="badge badge-ok">{b.status}</span></td>
                  <td className="mono">{formatDate(b.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {role === 'admin' && (
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Admin Restore &amp; Verify</h2>
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!archivePath.trim() || !targetDir.trim()) return;
              restoreVerifyMut.mutate();
            }}
            className="form-grid"
          >
            <label className="field">
              <span className="metric-label">Archive Path (within backups_root)</span>
              <input
                className="input mono"
                placeholder="/data/backups/snapshot.tar.gz"
                value={archivePath}
                onChange={(e) => setArchivePath(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span className="metric-label">Isolated Target Directory</span>
              <input
                className="input mono"
                placeholder="/tmp/stowpost-verify"
                value={targetDir}
                onChange={(e) => setTargetDir(e.target.value)}
                required
              />
            </label>
            <div>
              <button type="submit" className="btn" disabled={restoreVerifyMut.isPending}>
                {restoreVerifyMut.isPending ? 'Verifying...' : 'Verify & Restore'}
              </button>
            </div>
          </form>
        </div>
      )}
    </>
  );
}
