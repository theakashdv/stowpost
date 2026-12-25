import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowRightLeft,
  Code2,
  Copy,
  Download,
  History,
  KeyRound,
  Play,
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
  ObjectVersionRecord,
  StorageObject,
  StorageProvider,
} from '../api';

interface ObjectInspectorProps {
  object: StorageObject | null;
  providers: StorageProvider[];
  onClose: () => void;
  onStatus: (msg: string, isError?: boolean) => void;
  onOpenInEditor?: (obj: StorageObject) => void;
  onOpenInMediaPlayer?: (obj: StorageObject) => void;
}

export function ObjectInspector({
  object,
  providers,
  onClose,
  onStatus,
  onOpenInEditor,
  onOpenInMediaPlayer,
}: ObjectInspectorProps) {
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

  useEffect(() => {
    setSignedResult(null);
    setNewTag('');
  }, [object?.id]);

  useEffect(() => {
    const currentProvIds = new Set((object?.locations ?? []).map((l) => l.provider_id));
    const alternate = providers.find((p) => !currentProvIds.has(p.id));
    if (alternate) {
      setTargetProviderId(alternate.id);
    } else if (!targetProviderId && providers.length > 0) {
      setTargetProviderId(providers[0].id);
    }
  }, [object?.id, object?.locations, providers]);

  const detailQuery = useQuery({
    queryKey: ['object-detail', object?.id],
    queryFn: async () => {
      if (!object) return null;
      return apiFetch<StorageObject>(`/v1/objects/${object.id}`);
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

  const versionsQuery = useQuery({
    queryKey: ['object-versions', object?.id],
    queryFn: async () => {
      if (!object) return [];
      return apiFetch<ObjectVersionRecord[]>(`/v1/objects/${object.id}/versions`);
    },
    enabled: Boolean(object?.id),
    retry: false,
  });

  const refreshObject = async () => {
    await qc.invalidateQueries({ queryKey: ['object-detail', object?.id] });
    await qc.invalidateQueries({ queryKey: ['object-tags', object?.id] });
    await qc.invalidateQueries({ queryKey: ['object-versions', object?.id] });
    await qc.invalidateQueries({ queryKey: ['objects'] });
    await qc.invalidateQueries({ queryKey: ['usage'] });
  };

  const addTagMut = useMutation({
    mutationFn: (vars: { tag: string; color: string }) =>
      apiFetch(`/v1/objects/${object!.id}/tags`, { method: 'POST', body: JSON.stringify(vars) }),
    onSuccess: async () => {
      setNewTag('');
      onStatus('Tag added.');
      await refreshObject();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const removeTagMut = useMutation({
    mutationFn: (tag: string) =>
      apiFetch(`/v1/objects/${object!.id}/tags/${encodeURIComponent(tag)}`, { method: 'DELETE' }),
    onSuccess: async () => {
      onStatus('Tag removed.');
      await refreshObject();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const signedUrlMut = useMutation({
    mutationFn: () =>
      apiFetch<{ token: string; expires_at_unix: number; image_url: string; video_url: string }>(
        `/v1/objects/${object!.id}/signed-url`,
        { method: 'POST', body: JSON.stringify({ expires_in_seconds: Number(signedExpiry) || 900, action: 'read' }) }
      ),
    onSuccess: (data) => {
      setSignedResult(data);
      onStatus('Signed URL generated.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const shareMut = useMutation({
    mutationFn: () =>
      apiFetch<{ url: string }>('/v1/shares', {
        method: 'POST',
        body: JSON.stringify({ object_id: object!.id, expires_in_seconds: Number(signedExpiry) || 900 }),
      }),
    onSuccess: (s) => onStatus(`Expiring share link: ${window.location.origin}${s.url}`),
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const migrateMut = useMutation({
    mutationFn: () =>
      apiFetch(`/v1/objects/${object!.id}/migrate`, {
        method: 'POST',
        body: JSON.stringify({ target_provider_id: targetProviderId, keep_source: keepSource }),
      }),
    onSuccess: async () => {
      onStatus('Object migrated to target provider with stable ID.');
      await refreshObject();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const restoreVersionMut = useMutation({
    mutationFn: (versionNum: number) =>
      apiFetch(`/v1/objects/${object!.id}/versions/${versionNum}/restore`, { method: 'POST' }),
    onSuccess: async (_, versionNum) => {
      onStatus(`Restored version v${versionNum}.`);
      await refreshObject();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const deleteMut = useMutation({
    mutationFn: () => apiFetch(`/v1/objects/${object!.id}`, { method: 'DELETE' }),
    onSuccess: async () => {
      onStatus('Object moved to Trash.');
      await refreshObject();
      onClose();
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  if (!object) {
    return (
      <div className="muted" style={{ padding: 12, fontSize: 12 }}>
        Select a file or object in Explorer or Search to inspect metadata, replicas, versions, tags, and signed URLs.
      </div>
    );
  }

  const obj = detailQuery.data ?? object;
  const providerNameById = new Map(providers.map((p) => [p.id, `${p.name} (${p.kind})`]));
  const isTextLike =
    obj.mime_type.startsWith('text/') ||
    obj.mime_type === 'application/json' ||
    obj.object_key.match(/\.(txt|md|json|ya?ml|toml|html?|css|tsx?|jsx?)$/i) !== null;
  const isMediaLike = obj.mime_type.startsWith('image/') || obj.mime_type.startsWith('video/') || obj.mime_type.startsWith('audio/');

  return (
    <div style={{ display: 'grid', gap: 10, paddingBottom: 24 }}>
      <div className="topbar">
        <div style={{ minWidth: 0 }}>
          <div className="metric-label">Inspector</div>
          <div className="mono" style={{ fontWeight: 700, fontSize: 12, wordBreak: 'break-all' }}>
            {obj.object_key}
          </div>
        </div>
        <button type="button" className="btn btn-sm" onClick={onClose} aria-label="Close inspector">
          <X size={12} />
        </button>
      </div>

      <div className="row-actions">
        <a className="btn btn-sm btn-primary" href={`/v1/objects/${obj.id}/download`}>
          <Download size={12} /> Download
        </a>
        {isMediaLike && onOpenInMediaPlayer && (
          <button type="button" className="btn btn-sm" onClick={() => onOpenInMediaPlayer(obj)}>
            <Play size={12} /> Media Player
          </button>
        )}
        {isTextLike && onOpenInEditor && (
          <button type="button" className="btn btn-sm" onClick={() => onOpenInEditor(obj)}>
            <Code2 size={12} /> Code Editor
          </button>
        )}
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => {
            navigator.clipboard?.writeText(obj.id).catch(() => {});
            onStatus('Object ID copied.');
          }}
        >
          <Copy size={12} /> ID
        </button>
        <button
          type="button"
          className="btn btn-sm btn-danger"
          onClick={() => deleteMut.mutate()}
          disabled={deleteMut.isPending}
        >
          <Trash2 size={12} /> Delete
        </button>
      </div>

      <div className="panel" style={{ marginBottom: 0 }}>
        <div style={{ display: 'grid', gap: 4, fontSize: 11 }}>
          <div><span className="muted">ID:</span> <span className="mono">{obj.id}</span></div>
          <div><span className="muted">MIME:</span> <span className="mono">{obj.mime_type}</span></div>
          <div><span className="muted">Size:</span> <span className="tabular">{formatBytes(obj.size_bytes)}</span></div>
          <div><span className="muted">Class:</span> <span className="badge badge-cobalt">{obj.storage_class}</span></div>
          <div><span className="muted">SHA-256:</span> <span className="mono">{obj.sha256 ? `${obj.sha256.slice(0, 24)}...` : '—'}</span></div>
          <div><span className="muted">Created:</span> {formatDate(obj.created_at)}</div>
        </div>
      </div>

      <div className="panel" style={{ marginBottom: 0 }}>
        <div className="metric-label" style={{ marginBottom: 6 }}>
          <History size={11} style={{ verticalAlign: 'middle' }} /> Version History
        </div>
        {(versionsQuery.data ?? []).length === 0 ? (
          <div className="muted" style={{ fontSize: 11 }}>Loading versions...</div>
        ) : (
          <div style={{ display: 'grid', gap: 4 }}>
            {(versionsQuery.data ?? []).map((v) => (
              <div
                key={v.id}
                style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11 }}
              >
                <span className="mono">
                  v{v.version_number} · {formatBytes(v.size_bytes)} {v.is_current ? '(current)' : ''}
                </span>
                {!v.is_current && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => restoreVersionMut.mutate(v.version_number)}
                    disabled={restoreVersionMut.isPending}
                  >
                    <RotateCcw size={10} /> Restore
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="panel" style={{ marginBottom: 0 }}>
        <div className="metric-label" style={{ marginBottom: 6 }}>Replicas ({obj.locations?.length ?? 0})</div>
        {(obj.locations ?? []).map((loc) => (
          <div key={loc.id} style={{ fontSize: 11, marginBottom: 4 }}>
            <div>
              <strong>{providerNameById.get(loc.provider_id) ?? loc.provider_id}</strong>{' '}
              <span className="badge">{loc.replica_role}</span>
            </div>
            <div className="mono muted">{loc.physical_key}</div>
          </div>
        ))}
        {providers.length > 0 && (
          <div style={{ display: 'grid', gap: 6, marginTop: 6 }}>
            <select
              className="select"
              value={targetProviderId}
              onChange={(e) => setTargetProviderId(e.target.value)}
              aria-label="Target migration provider"
            >
              {providers.map((p) => (
                <option key={p.id} value={p.id}>{p.name} ({p.kind})</option>
              ))}
            </select>
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11 }}>
              <input type="checkbox" checked={keepSource} onChange={(e) => setKeepSource(e.target.checked)} />
              <span>Keep source replica</span>
            </label>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => migrateMut.mutate()}
              disabled={migrateMut.isPending || !targetProviderId}
            >
              <ArrowRightLeft size={11} /> Migrate Provider
            </button>
          </div>
        )}
      </div>

      <div className="panel" style={{ marginBottom: 0 }}>
        <div className="metric-label" style={{ marginBottom: 6 }}>Tags</div>
        <div className="row-actions" style={{ marginBottom: 6 }}>
          {(tagsQuery.data ?? []).map((entry) => {
            const name = typeof entry === 'string' ? entry : entry.tag;
            return (
              <span key={name} className="badge badge-cobalt" style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
                <Tag size={10} /> {name}
                <button
                  type="button"
                  style={{ border: 'none', background: 'transparent', cursor: 'pointer', padding: 0 }}
                  onClick={() => removeTagMut.mutate(name)}
                  aria-label={`Remove tag ${name}`}
                >
                  ×
                </button>
              </span>
            );
          })}
        </div>
        <form
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            if (newTag.trim()) addTagMut.mutate({ tag: newTag.trim(), color: tagColor });
          }}
          style={{ display: 'flex', gap: 4 }}
        >
          <input className="input" style={{ flex: 1 }} placeholder="tag" value={newTag} onChange={(e) => setNewTag(e.target.value)} />
          <input className="input" style={{ width: 64 }} value={tagColor} onChange={(e) => setTagColor(e.target.value)} />
          <button type="submit" className="btn btn-sm">Add</button>
        </form>
      </div>

      <div className="panel" style={{ marginBottom: 0 }}>
        <div className="metric-label" style={{ marginBottom: 6 }}>Signed &amp; Expiring Links</div>
        <div className="row-actions">
          <input
            type="number"
            min={60}
            className="input"
            style={{ width: 84 }}
            value={signedExpiry}
            onChange={(e) => setSignedExpiry(e.target.value)}
            aria-label="TTL seconds"
          />
          <button type="button" className="btn btn-sm" onClick={() => signedUrlMut.mutate()}>
            <KeyRound size={11} /> Sign URL
          </button>
          <button type="button" className="btn btn-sm" onClick={() => shareMut.mutate()}>
            <Share2 size={11} /> Expiring Share
          </button>
        </div>
        {signedResult && (
          <div style={{ marginTop: 6, fontSize: 11 }}>
            <div className="mono" style={{ wordBreak: 'break-all' }}>{signedResult.image_url}</div>
            <div className="mono muted" style={{ wordBreak: 'break-all' }}>{signedResult.video_url}</div>
          </div>
        )}
      </div>
    </div>
  );
}
