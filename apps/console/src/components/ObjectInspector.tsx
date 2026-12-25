import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowRightLeft,
  Copy,
  Download,
  KeyRound,
  RotateCcw,
  Share2,
  Tag,
  Trash2,
  X,
} from 'lucide-react';
import { FormEvent, useEffect, useState } from 'react';
import {
  apiFetch,
  asArray,
  formatBytes,
  formatDate,
  getErrorMessage,
  ObjectTag,
  StorageObject,
  StorageProvider,
} from '../api';

interface ObjectInspectorProps {
  object: StorageObject | null;
  providers: StorageProvider[];
  onClose: () => void;
  onStatus: (msg: string, isError?: boolean) => void;
}

export function ObjectInspector({ object, providers, onClose, onStatus }: ObjectInspectorProps) {
  const qc = useQueryClient();
  const [newTag, setNewTag] = useState('');
  const [tagColor, setTagColor] = useState('cobalt');
  const [signedExpiry, setSignedExpiry] = useState('900');
  const [signedResult, setSignedResult] = useState<{
    token: string;
    expires_at_unix: number;
    image_url: string;
    video_url: string;
  } | null>(null);
  const [targetProviderId, setTargetProviderId] = useState('');
  const [keepSource, setKeepSource] = useState(false);
  const [localMsg, setLocalMsg] = useState<{ text: string; isError: boolean } | null>(null);

  useEffect(() => {
    setSignedResult(null);
    setLocalMsg(null);
    setNewTag('');
  }, [object?.id]);

  useEffect(() => {
    if (!targetProviderId && providers.length > 0) {
      setTargetProviderId(providers[0].id);
    }
  }, [providers, targetProviderId]);

  useEffect(() => {
    if (!object) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [object, onClose]);

  const detailQuery = useQuery({
    queryKey: ['object-detail', object?.id],
    queryFn: async () => {
      if (!object) return null;
      try {
        return await apiFetch<StorageObject>(`/v1/objects/${object.id}?include_deleted=true`);
      } catch {
        return await apiFetch<StorageObject>(`/v1/objects/${object.id}`);
      }
    },
    enabled: Boolean(object?.id),
    retry: false,
  });

  const tagsQuery = useQuery({
    queryKey: ['object-tags', object?.id],
    queryFn: async () => {
      if (!object) return [];
      const res = await apiFetch<Array<string | ObjectTag> | { items: Array<string | ObjectTag> }>(
        `/v1/objects/${object.id}/tags`
      );
      return asArray(res);
    },
    enabled: Boolean(object?.id),
    retry: false,
  });

  const notify = (text: string, isError = false) => {
    setLocalMsg({ text, isError });
    onStatus(text, isError);
  };

  const refreshObject = async () => {
    await qc.invalidateQueries({ queryKey: ['object-detail', object?.id] });
    await qc.invalidateQueries({ queryKey: ['object-tags', object?.id] });
    await qc.invalidateQueries({ queryKey: ['objects'] });
    await qc.invalidateQueries({ queryKey: ['dam-search'] });
    await qc.invalidateQueries({ queryKey: ['usage'] });
  };

  const addTagMut = useMutation({
    mutationFn: async (vars: { tag: string; color: string }) =>
      apiFetch(`/v1/objects/${object!.id}/tags`, {
        method: 'POST',
        body: JSON.stringify(vars),
      }),
    onSuccess: async () => {
      setNewTag('');
      notify('Tag added.');
      await refreshObject();
    },
    onError: (err) => notify(getErrorMessage(err), true),
  });

  const removeTagMut = useMutation({
    mutationFn: async (tag: string) =>
      apiFetch(`/v1/objects/${object!.id}/tags/${encodeURIComponent(tag)}`, {
        method: 'DELETE',
      }),
    onSuccess: async () => {
      notify('Tag removed.');
      await refreshObject();
    },
    onError: (err) => notify(getErrorMessage(err), true),
  });

  const signedUrlMut = useMutation({
    mutationFn: async () =>
      apiFetch<{
        token: string;
        expires_at_unix: number;
        image_url: string;
        video_url: string;
      }>(`/v1/objects/${object!.id}/signed-url`, {
        method: 'POST',
        body: JSON.stringify({ expires_in_seconds: Number(signedExpiry) || 900, action: 'read' }),
      }),
    onSuccess: (data) => {
      setSignedResult(data);
      notify('Signed URL generated.');
    },
    onError: (err) => notify(getErrorMessage(err), true),
  });

  const shareMut = useMutation({
    mutationFn: async () =>
      apiFetch<{ url: string }>('/v1/shares', {
        method: 'POST',
        body: JSON.stringify({ object_id: object!.id, expires_in_seconds: Number(signedExpiry) || 900 }),
      }),
    onSuccess: (s) => {
      notify(`Share URL created: ${window.location.origin}${s.url}`);
    },
    onError: (err) => notify(getErrorMessage(err), true),
  });

  const restoreMut = useMutation({
    mutationFn: async () => apiFetch<StorageObject>(`/v1/objects/${object!.id}/restore`, { method: 'POST' }),
    onSuccess: async () => {
      notify('Object restored.');
      await refreshObject();
    },
    onError: (err) => notify(getErrorMessage(err), true),
  });

  const migrateMut = useMutation({
    mutationFn: async () =>
      apiFetch(`/v1/objects/${object!.id}/migrate`, {
        method: 'POST',
        body: JSON.stringify({ target_provider_id: targetProviderId, keep_source: keepSource }),
      }),
    onSuccess: async () => {
      notify('Object migrated to target provider.');
      await refreshObject();
    },
    onError: (err) => notify(getErrorMessage(err), true),
  });

  const deleteMut = useMutation({
    mutationFn: async () => apiFetch(`/v1/objects/${object!.id}`, { method: 'DELETE' }),
    onSuccess: async () => {
      notify('Object soft-deleted.');
      await refreshObject();
    },
    onError: (err) => notify(getErrorMessage(err), true),
  });

  if (!object) return null;

  const rec = detailQuery.data ?? object;
  const locations = rec.locations ?? [];
  const rawTags = tagsQuery.data ?? rec.tags ?? [];
  const normalizedTags: ObjectTag[] = rawTags.map((t) =>
    typeof t === 'string' ? { tag: t, color: 'slate' } : t
  );
  const providerMap = new Map(providers.map((p) => [p.id, p]));
  const isDeleted = Boolean(rec.is_deleted);

  const copyText = async (label: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      notify(`Copied ${label} to clipboard.`);
    } catch {
      notify(`Copy failed — ${label}: ${value}`, true);
    }
  };

  const handleAddTag = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = newTag.trim();
    if (!trimmed) return;
    addTagMut.mutate({ tag: trimmed, color: tagColor });
  };

  return (
    <div
      className="drawer-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside
        className="inspector-drawer"
        role="dialog"
        aria-modal="true"
        aria-label="Object Property Inspector"
      >
        <div className="inspector-header">
          <div style={{ minWidth: 0 }}>
            <div className="metric-label">Object Property Inspector</div>
            <div
              className="mono"
              style={{
                fontWeight: 700,
                fontSize: 13,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
              title={rec.object_key}
            >
              {rec.object_key}
            </div>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClose} aria-label="Close inspector">
            <X size={14} /> Close
          </button>
        </div>

        <div className="inspector-body">
          {localMsg && (
            <div className={`banner ${localMsg.isError ? 'banner-error' : 'banner-ok'}`} role="status">
              <span>{localMsg.text}</span>
              <button type="button" className="btn btn-sm" onClick={() => setLocalMsg(null)} aria-label="Dismiss message">
                <X size={12} />
              </button>
            </div>
          )}

          {detailQuery.isError && (
            <div className="banner banner-error" role="alert">
              Failed to load full object record: {getErrorMessage(detailQuery.error)}
            </div>
          )}

          <section className="subpanel" aria-label="Core metadata">
            <h2 className="subpanel-title">Metadata &amp; Integrity</h2>
            <div className="kv-grid">
              <div className="kv-key">Logical Key</div>
              <div className="kv-val mono">{rec.object_key}</div>

              <div className="kv-key">Object ID</div>
              <div className="kv-val mono" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <span>{rec.id}</span>
                <button type="button" className="btn btn-sm" onClick={() => copyText('Object ID', rec.id)} aria-label="Copy object ID">
                  <Copy size={12} />
                </button>
              </div>

              <div className="kv-key">Bucket ID</div>
              <div className="kv-val mono">{rec.bucket_id}</div>

              <div className="kv-key">MIME Type</div>
              <div className="kv-val">{rec.mime_type}</div>

              <div className="kv-key">Size</div>
              <div className="kv-val">
                {formatBytes(rec.size_bytes)} <span className="muted mono">({rec.size_bytes} B)</span>
              </div>

              <div className="kv-key">SHA-256</div>
              <div className="kv-val mono" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <span>{rec.sha256 || '—'}</span>
                {rec.sha256 && (
                  <button type="button" className="btn btn-sm" onClick={() => copyText('SHA-256', rec.sha256)} aria-label="Copy SHA-256">
                    <Copy size={12} />
                  </button>
                )}
              </div>

              <div className="kv-key">Storage Class</div>
              <div className="kv-val">
                <span className="badge badge-cobalt">{rec.storage_class}</span>
              </div>

              <div className="kv-key">State</div>
              <div className="kv-val row-actions">
                <span className={`badge ${isDeleted ? 'badge-danger' : 'badge-ok'}`}>
                  {isDeleted ? 'deleted' : 'active'}
                </span>
                {rec.expires_at && (
                  <span className="badge badge-warn">TTL: {formatDate(rec.expires_at)}</span>
                )}
              </div>

              <div className="kv-key">Created</div>
              <div className="kv-val mono">{formatDate(rec.created_at)}</div>
            </div>
          </section>

          <section className="subpanel" aria-label="Physical replicas">
            <h2 className="subpanel-title">Physical Replicas ({locations.length})</h2>
            {locations.length === 0 ? (
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                {detailQuery.isLoading ? 'Loading physical locations...' : 'No active physical replica records returned.'}
              </p>
            ) : (
              <div style={{ display: 'grid', gap: 8 }}>
                {locations.map((loc) => {
                  const prov = providerMap.get(loc.provider_id);
                  return (
                    <div
                      key={loc.id}
                      style={{
                        border: '1px solid var(--border)',
                        borderRadius: 5,
                        padding: 10,
                        background: 'var(--bg-subtle)',
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, marginBottom: 4 }}>
                        <strong>{prov ? `${prov.name} (${prov.kind})` : loc.provider_id}</strong>
                        <div className="row-actions">
                          <span className="badge badge-cobalt">{loc.replica_role}</span>
                          <span className={`badge ${loc.status === 'active' ? 'badge-ok' : 'badge-warn'}`}>
                            {loc.status}
                          </span>
                        </div>
                      </div>
                      <div className="mono muted" style={{ wordBreak: 'break-all' }}>
                        key: {loc.physical_key}
                      </div>
                      <div className="mono muted" style={{ marginTop: 2 }}>
                        {formatBytes(loc.size_bytes)} · sha256: {String(loc.sha256 || '').slice(0, 16)}…
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <section className="subpanel" aria-label="Object tags">
            <h2 className="subpanel-title">Tags</h2>
            {tagsQuery.isError && (
              <div className="muted" style={{ fontSize: 12, marginBottom: 8 }}>
                Tags endpoint unavailable ({getErrorMessage(tagsQuery.error)}).
              </div>
            )}
            <div className="row-actions" style={{ marginBottom: 10 }}>
              {normalizedTags.length === 0 ? (
                <span className="muted" style={{ fontSize: 13 }}>No tags attached.</span>
              ) : (
                normalizedTags.map((t) => (
                  <span key={t.tag} className="badge badge-cobalt" style={{ gap: 6 }}>
                    <Tag size={11} />
                    <span>{t.tag}</span>
                    <button
                      type="button"
                      onClick={() => removeTagMut.mutate(t.tag)}
                      disabled={removeTagMut.isPending}
                      aria-label={`Remove tag ${t.tag}`}
                      style={{
                        border: 'none',
                        background: 'transparent',
                        color: 'inherit',
                        cursor: 'pointer',
                        padding: 0,
                        display: 'inline-flex',
                      }}
                    >
                      <X size={12} />
                    </button>
                  </span>
                ))
              )}
            </div>
            <form onSubmit={handleAddTag} style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <input
                className="input"
                aria-label="New tag name"
                placeholder="Add tag (e.g. release-v2)"
                value={newTag}
                onChange={(e) => setNewTag(e.target.value)}
                style={{ flex: 1, minWidth: 140 }}
              />
              <select
                className="select"
                aria-label="Tag color"
                value={tagColor}
                onChange={(e) => setTagColor(e.target.value)}
              >
                <option value="cobalt">cobalt</option>
                <option value="slate">slate</option>
                <option value="ok">green</option>
                <option value="warn">amber</option>
              </select>
              <button type="submit" className="btn" disabled={addTagMut.isPending || !newTag.trim()}>
                {addTagMut.isPending ? 'Adding...' : 'Add Tag'}
              </button>
            </form>
          </section>

          <section className="subpanel" aria-label="Signed URL and sharing">
            <h2 className="subpanel-title">Signed URL Generator &amp; Share</h2>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <select
                className="select"
                aria-label="Signed URL expiration"
                value={signedExpiry}
                onChange={(e) => setSignedExpiry(e.target.value)}
              >
                <option value="300">5 minutes</option>
                <option value="900">15 minutes</option>
                <option value="3600">1 hour</option>
                <option value="86400">24 hours</option>
              </select>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => signedUrlMut.mutate()}
                disabled={signedUrlMut.isPending}
              >
                <KeyRound size={14} /> {signedUrlMut.isPending ? 'Signing...' : 'Generate Signed URL'}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => shareMut.mutate()}
                disabled={shareMut.isPending}
              >
                <Share2 size={14} /> Create Share Link
              </button>
            </div>
            {signedResult && (
              <div style={{ marginTop: 10, display: 'grid', gap: 6 }}>
                <div className="mono" style={{ fontSize: 12 }}>
                  Image: {window.location.origin}{signedResult.image_url}{' '}
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => copyText('Signed Image URL', `${window.location.origin}${signedResult.image_url}`)}
                  >
                    Copy
                  </button>
                </div>
                <div className="mono" style={{ fontSize: 12 }}>
                  Video: {window.location.origin}{signedResult.video_url}{' '}
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => copyText('Signed Video URL', `${window.location.origin}${signedResult.video_url}`)}
                  >
                    Copy
                  </button>
                </div>
              </div>
            )}
          </section>

          <section className="subpanel" aria-label="Object lifecycle and migration actions">
            <h2 className="subpanel-title">Actions (Download / Restore / Migrate)</h2>
            <div className="row-actions" style={{ marginBottom: 12 }}>
              <a className="btn" href={`/v1/objects/${rec.id}/download`}>
                <Download size={14} /> Download
              </a>
              <button
                type="button"
                className="btn"
                onClick={() => restoreMut.mutate()}
                disabled={restoreMut.isPending}
              >
                <RotateCcw size={14} /> {restoreMut.isPending ? 'Restoring...' : 'Restore'}
              </button>
              {!isDeleted && (
                <button
                  type="button"
                  className="btn btn-danger"
                  onClick={() => deleteMut.mutate()}
                  disabled={deleteMut.isPending}
                >
                  <Trash2 size={14} /> {deleteMut.isPending ? 'Deleting...' : 'Soft Delete'}
                </button>
              )}
            </div>

            {providers.length > 0 && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <select
                  className="select"
                  aria-label="Target storage provider"
                  value={targetProviderId}
                  onChange={(e) => setTargetProviderId(e.target.value)}
                >
                  {providers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.kind})
                    </option>
                  ))}
                </select>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                  <input
                    type="checkbox"
                    checked={keepSource}
                    onChange={(e) => setKeepSource(e.target.checked)}
                  />
                  Keep source replica
                </label>
                <button
                  type="button"
                  className="btn"
                  onClick={() => migrateMut.mutate()}
                  disabled={migrateMut.isPending || !targetProviderId}
                >
                  <ArrowRightLeft size={14} /> {migrateMut.isPending ? 'Migrating...' : 'Migrate'}
                </button>
              </div>
            )}
          </section>
        </div>
      </aside>
    </div>
  );
}
