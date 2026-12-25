import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Copy, FolderPlus, Search, Sparkles, Tag } from 'lucide-react';
import { FormEvent, useEffect, useState } from 'react';
import {
  apiFetch,
  asArray,
  CollectionRecord,
  DuplicateGroup,
  formatBytes,
  formatDate,
  getErrorMessage,
  StorageObject,
} from '../api';

interface DamSearchViewProps {
  initialQuery?: string;
  onInspectObject: (obj: StorageObject) => void;
  onStatus: (msg: string, isError?: boolean) => void;
}

const SEARCH_OPERATORS = [
  { label: 'mime:image/*', value: 'mime:image/*' },
  { label: 'mime:video/*', value: 'mime:video/*' },
  { label: 'class:WARM', value: 'class:WARM' },
  { label: 'tag:release', value: 'tag:release' },
  { label: 'ext:pdf', value: 'ext:pdf' },
  { label: 'size:>1048576', value: 'size:>1048576' },
  { label: 'sha:', value: 'sha:' },
];

export function DamSearchView({ initialQuery = '', onInspectObject, onStatus }: DamSearchViewProps) {
  const qc = useQueryClient();
  const [queryInput, setQueryInput] = useState(initialQuery);
  const [submittedQuery, setSubmittedQuery] = useState(initialQuery);

  const [colName, setColName] = useState('');
  const [colDesc, setColDesc] = useState('');
  const [colSmart, setColSmart] = useState(false);
  const [colSmartQuery, setColSmartQuery] = useState('');
  const [selectedCollectionId, setSelectedCollectionId] = useState('');
  const [targetCollectionByObj, setTargetCollectionByObj] = useState<Record<string, string>>({});

  useEffect(() => {
    if (initialQuery) {
      setQueryInput(initialQuery);
      setSubmittedQuery(initialQuery);
    }
  }, [initialQuery]);

  const searchQuery = useQuery({
    queryKey: ['dam-search', submittedQuery],
    queryFn: async () => {
      const q = submittedQuery.trim();
      const res = await apiFetch<StorageObject[] | { items: StorageObject[] }>(
        `/v1/search?q=${encodeURIComponent(q)}`
      );
      return asArray(res);
    },
    enabled: submittedQuery.trim().length > 0,
    retry: false,
  });

  const collectionsQuery = useQuery({
    queryKey: ['collections'],
    queryFn: async () =>
      asArray(await apiFetch<CollectionRecord[] | { items: CollectionRecord[] }>('/v1/collections')),
    retry: false,
  });

  const collections = collectionsQuery.data ?? [];

  useEffect(() => {
    if (!selectedCollectionId && collections.length > 0) {
      setSelectedCollectionId(collections[0].id);
    }
  }, [collections, selectedCollectionId]);

  const activeCollection = collections.find((c) => c.id === selectedCollectionId) ?? null;

  const collectionItemsQuery = useQuery({
    queryKey: ['collection-items', activeCollection?.id],
    queryFn: async () => {
      const res = await apiFetch<StorageObject[] | { items: StorageObject[] }>(
        `/v1/collections/${activeCollection!.id}/items`
      );
      return asArray(res);
    },
    enabled: Boolean(activeCollection?.id),
    retry: false,
  });

  const duplicatesQuery = useQuery({
    queryKey: ['duplicates'],
    queryFn: async () =>
      asArray(await apiFetch<DuplicateGroup[] | { items: DuplicateGroup[]; groups?: DuplicateGroup[] }>('/v1/duplicates').then((d) => {
        if (!Array.isArray(d) && d && 'groups' in d && Array.isArray(d.groups)) {
          return d.groups;
        }
        return d;
      })),
    retry: false,
  });

  const createCollectionMut = useMutation({
    mutationFn: async () =>
      apiFetch<CollectionRecord>('/v1/collections', {
        method: 'POST',
        body: JSON.stringify({
          name: colName.trim(),
          description: colDesc.trim(),
          is_smart: colSmart,
          smart_query: colSmart ? colSmartQuery.trim() : null,
        }),
      }),
    onSuccess: async (created) => {
      setColName('');
      setColDesc('');
      setColSmartQuery('');
      onStatus(`Created collection "${created.name}".`);
      await qc.invalidateQueries({ queryKey: ['collections'] });
      if (created?.id) setSelectedCollectionId(created.id);
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const addItemToCollectionMut = useMutation({
    mutationFn: async (vars: { collectionId: string; objectId: string }) =>
      apiFetch(`/v1/collections/${vars.collectionId}/items`, {
        method: 'POST',
        body: JSON.stringify({ object_id: vars.objectId }),
      }),
    onSuccess: async (_, vars) => {
      onStatus('Object added to collection.');
      await qc.invalidateQueries({ queryKey: ['collection-items', vars.collectionId] });
      await qc.invalidateQueries({ queryKey: ['collections'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const handleSearchSubmit = (e: FormEvent) => {
    e.preventDefault();
    setSubmittedQuery(queryInput.trim());
  };

  const handleCreateCollection = (e: FormEvent) => {
    e.preventDefault();
    if (!colName.trim()) return;
    createCollectionMut.mutate();
  };

  const searchResults = searchQuery.data ?? [];
  const duplicates = duplicatesQuery.data ?? [];
  const staticCollections = collections.filter((c) => !c.is_smart);

  return (
    <>
      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">Operator Search</h2>
        </div>
        <form onSubmit={handleSearchSubmit} style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
          <input
            className="input"
            aria-label="Search query with operators"
            placeholder="Search with operators: mime:image/* class:WARM tag:brand ext:png size:>10240"
            value={queryInput}
            onChange={(e) => setQueryInput(e.target.value)}
            style={{ flex: 1, minWidth: 240 }}
          />
          <button type="submit" className="btn btn-primary" disabled={!queryInput.trim()}>
            <Search size={14} /> Search
          </button>
        </form>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
          <span className="muted" style={{ fontSize: 12 }}>Insert operator:</span>
          {SEARCH_OPERATORS.map((op) => (
            <button
              key={op.label}
              type="button"
              className="chip-btn mono"
              onClick={() => setQueryInput((prev) => (prev ? `${prev.trim()} ${op.value}` : op.value))}
            >
              {op.label}
            </button>
          ))}
        </div>

        {searchQuery.isError && (
          <div className="banner banner-error" role="alert" style={{ marginTop: 12, marginBottom: 0 }}>
            Search failed: {getErrorMessage(searchQuery.error)}
          </div>
        )}

        {submittedQuery && !searchQuery.isError && (
          <div style={{ marginTop: 14 }}>
            <div className="metric-label" style={{ marginBottom: 8 }}>
              Results for "{submittedQuery}" ({searchQuery.isFetching ? '...' : searchResults.length})
            </div>
            {searchResults.length === 0 ? (
              <p className="muted" style={{ margin: 0 }}>No objects matched the query.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Key</th>
                      <th>MIME</th>
                      <th>Size</th>
                      <th>Class</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {searchResults.map((obj) => {
                      const targetCol = targetCollectionByObj[obj.id] || staticCollections[0]?.id || '';
                      return (
                        <tr key={obj.id}>
                          <td className="mono">{obj.object_key}</td>
                          <td>{obj.mime_type}</td>
                          <td>{formatBytes(obj.size_bytes)}</td>
                          <td><span className="badge badge-cobalt">{obj.storage_class}</span></td>
                          <td className="row-actions">
                            <button type="button" className="btn btn-sm" onClick={() => onInspectObject(obj)}>
                              Inspect
                            </button>
                            {staticCollections.length > 0 && (
                              <>
                                <select
                                  className="select"
                                  aria-label={`Collection for ${obj.object_key}`}
                                  value={targetCol}
                                  onChange={(e) =>
                                    setTargetCollectionByObj((m) => ({ ...m, [obj.id]: e.target.value }))
                                  }
                                  style={{ padding: '4px 8px', minHeight: 28, fontSize: 12 }}
                                >
                                  {staticCollections.map((c) => (
                                    <option key={c.id} value={c.id}>{c.name}</option>
                                  ))}
                                </select>
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  disabled={!targetCol || addItemToCollectionMut.isPending}
                                  onClick={() =>
                                    addItemToCollectionMut.mutate({ collectionId: targetCol, objectId: obj.id })
                                  }
                                >
                                  Add to Collection
                                </button>
                              </>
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
        )}
      </div>

      <div className="split-grid">
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">
              <Tag size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
              DAM Collections ({collections.length})
            </h2>
          </div>

          <form onSubmit={handleCreateCollection} className="form-grid" style={{ marginBottom: 14 }}>
            <label className="field">
              <span className="metric-label">Name</span>
              <input
                className="input"
                placeholder="e.g. Brand Assets"
                value={colName}
                onChange={(e) => setColName(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span className="metric-label">Description</span>
              <input
                className="input"
                placeholder="Optional description"
                value={colDesc}
                onChange={(e) => setColDesc(e.target.value)}
              />
            </label>
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, paddingBottom: 6 }}>
              <input type="checkbox" checked={colSmart} onChange={(e) => setColSmart(e.target.checked)} />
              <span>Smart Collection</span>
            </label>
            {colSmart && (
              <label className="field">
                <span className="metric-label">Smart Query</span>
                <input
                  className="input mono"
                  placeholder="mime:image/* tag:approved"
                  value={colSmartQuery}
                  onChange={(e) => setColSmartQuery(e.target.value)}
                  required={colSmart}
                />
              </label>
            )}
            <div>
              <button type="submit" className="btn btn-primary" disabled={createCollectionMut.isPending}>
                <FolderPlus size={14} /> {createCollectionMut.isPending ? 'Creating...' : 'Create Collection'}
              </button>
            </div>
          </form>

          {collectionsQuery.isError ? (
            <div className="banner banner-error" role="alert">
              {getErrorMessage(collectionsQuery.error)}
            </div>
          ) : collections.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>No collections created yet.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Mode</th>
                    <th>Items / Query</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {collections.map((c) => {
                    const selected = c.id === activeCollection?.id;
                    return (
                      <tr key={c.id}>
                        <td>
                          <strong>{c.name}</strong>
                          {c.description && <div className="muted" style={{ fontSize: 12 }}>{c.description}</div>}
                        </td>
                        <td>
                          <span className={`badge ${c.is_smart ? 'badge-cobalt' : ''}`}>
                            {c.is_smart ? (
                              <>
                                <Sparkles size={11} /> smart
                              </>
                            ) : (
                              'curated'
                            )}
                          </span>
                        </td>
                        <td className="mono">
                          {c.is_smart ? c.smart_query || '—' : c.item_count ?? '—'}
                        </td>
                        <td>
                          <button
                            type="button"
                            className={`btn btn-sm ${selected ? 'btn-primary' : ''}`}
                            onClick={() => setSelectedCollectionId(c.id)}
                          >
                            {selected ? 'Viewing' : 'Open'}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {activeCollection && (
            <div style={{ marginTop: 14, paddingTop: 12, borderTop: '1px solid var(--border)' }}>
              <div className="metric-label" style={{ marginBottom: 8 }}>
                Items in "{activeCollection.name}"
              </div>
              {collectionItemsQuery.isError ? (
                <div className="banner banner-error" role="alert">
                  {getErrorMessage(collectionItemsQuery.error)}
                </div>
              ) : !(collectionItemsQuery.data?.length) ? (
                <p className="muted" style={{ margin: 0 }}>No matching objects in this collection.</p>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Key</th>
                        <th>MIME</th>
                        <th>Size</th>
                        <th>Inspect</th>
                      </tr>
                    </thead>
                    <tbody>
                      {collectionItemsQuery.data.map((obj) => (
                        <tr key={obj.id}>
                          <td className="mono">{obj.object_key}</td>
                          <td>{obj.mime_type}</td>
                          <td>{formatBytes(obj.size_bytes)}</td>
                          <td>
                            <button type="button" className="btn btn-sm" onClick={() => onInspectObject(obj)}>
                              Inspect
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">
              <Copy size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
              Tenant-Scoped Duplicate Content ({duplicates.length})
            </h2>
          </div>
          {duplicatesQuery.isError ? (
            <div className="banner banner-error" role="alert">
              {getErrorMessage(duplicatesQuery.error)}
            </div>
          ) : duplicates.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>No duplicate content hashes detected in this workspace.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>SHA-256</th>
                    <th>Copies</th>
                    <th>Object Size</th>
                    <th>Reclaimable</th>
                    <th>Objects</th>
                  </tr>
                </thead>
                <tbody>
                  {duplicates.map((dup) => {
                    const count = dup.object_count ?? dup.count ?? dup.objects?.length ?? dup.object_ids?.length ?? 0;
                    const reclaimable = dup.reclaimable_bytes ?? dup.wasted_bytes ?? Math.max(0, count - 1) * (dup.size_bytes || 0);
                    return (
                      <tr key={dup.sha256}>
                        <td className="mono">{dup.sha256.slice(0, 16)}…</td>
                        <td><span className="badge badge-warn">{count}</span></td>
                        <td>{formatBytes(dup.size_bytes)}</td>
                        <td>{formatBytes(reclaimable)}</td>
                        <td className="row-actions">
                          {dup.objects?.map((obj) => (
                            <button
                              key={obj.id}
                              type="button"
                              className="btn btn-sm"
                              onClick={() => onInspectObject(obj)}
                            >
                              {obj.object_key}
                            </button>
                          )) || <span className="mono muted">{dup.object_ids?.join(', ') || formatDate(null)}</span>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
