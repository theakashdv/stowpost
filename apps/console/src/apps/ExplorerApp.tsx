import {
  DndContext,
  DragEndEvent,
  PointerSensor,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import {
  ColumnDef,
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  SortingState,
  useReactTable,
} from '@tanstack/react-table';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useVirtualizer } from '@tanstack/react-virtual';
import Uppy from '@uppy/core';
import Tus from '@uppy/tus';
import {
  ArrowLeft,
  ArrowRight,
  Clock,
  Columns2,
  Copy,
  Download,
  Edit3,
  FolderPlus,
  LayoutGrid,
  List,
  RotateCcw,
  Scissors,
  Trash2,
  Upload,
} from 'lucide-react';
import { CSSProperties, FormEvent, ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import {
  apiFetch,
  Bucket,
  formatBytes,
  formatDate,
  getErrorMessage,
  Project,
  StorageObject,
  StorageProvider,
} from '../api';
import { useWorkspaceStore } from '../store/workspaceStore';
import {
  abortTusUpload,
  TusProgress,
  tusCursorKey,
  uploadFileResumable,
} from '../tusClient';

interface ExplorerAppProps {
  winId: string;
  userEmail: string;
  projects: Project[];
  buckets: Bucket[];
  providers: StorageProvider[];
  onStatus: (msg: string, isError?: boolean) => void;
}

type ViewMode = 'details' | 'compact' | 'grid' | 'thumbnails' | 'columns';

function DraggableRow({
  id,
  selected,
  onClick,
  children,
  style,
}: {
  id: string;
  selected: boolean;
  onClick: (e: React.MouseEvent) => void;
  children: ReactNode;
  style?: CSSProperties;
}) {
  const { attributes, listeners, setNodeRef, transform } = useDraggable({ id: `obj:${id}` });
  const dragStyle: CSSProperties = {
    ...style,
    ...(transform ? { transform: `translate3d(${transform.x}px, ${transform.y}px, 0)`, zIndex: 20 } : {}),
  };
  return (
    <tr
      ref={setNodeRef}
      style={dragStyle}
      className={selected ? 'row-selected' : undefined}
      onClick={onClick}
      {...attributes}
      {...listeners}
    >
      {children}
    </tr>
  );
}

function DroppableBucketChip({
  bucket,
  active,
  onSelect,
}: {
  bucket: Bucket;
  active: boolean;
  onSelect: () => void;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: `bucket:${bucket.id}` });
  return (
    <button
      ref={setNodeRef}
      type="button"
      className={`btn btn-sm ${active ? 'btn-primary' : ''}`}
      style={isOver ? { outline: '2px solid var(--cobalt)' } : undefined}
      onClick={onSelect}
    >
      {bucket.name} ({bucket.visibility})
    </button>
  );
}

function ExplorerPane({
  paneId,
  userEmail,
  projects,
  buckets,
  providers,
  onStatus,
}: {
  paneId: string;
  userEmail: string;
  projects: Project[];
  buckets: Bucket[];
  providers: StorageProvider[];
  onStatus: (msg: string, isError?: boolean) => void;
}) {
  const qc = useQueryClient();
  const {
    selectedObjectIds,
    setSelectedObjectIds,
    setInspectedObjectId,
    explorerBucketByWin,
    setExplorerBucket,
    explorerBack,
    explorerForward,
    clipboard,
    setClipboard,
    density,
  } = useWorkspaceStore();

  const currentBucketId = explorerBucketByWin[paneId] ?? buckets[0]?.id ?? '';
  const [viewMode, setViewMode] = useState<ViewMode>('details');
  const [addressText, setAddressText] = useState('');
  const [filterText, setFilterText] = useState('');
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [sorting, setSorting] = useState<SortingState>([]);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [confirmDeleteIds, setConfirmDeleteIds] = useState<string[] | null>(null);
  const [newBucketName, setNewBucketName] = useState('');
  const [newBucketVis, setNewBucketVis] = useState<'private' | 'public'>('private');
  const [newBucketProviderId, setNewBucketProviderId] = useState('');
  const [syncTargetProviderId, setSyncTargetProviderId] = useState('');
  const [newProjName, setNewProjName] = useState('');
  const [tusTask, setTusTask] = useState<{
    file: File;
    bucketId: string;
    progress: TusProgress;
    controller?: AbortController;
  } | null>(null);
  const [uppyStatus, setUppyStatus] = useState<string | null>(null);

  const activeBucket = buckets.find((b) => b.id === currentBucketId) ?? null;

  useEffect(() => {
    if (!explorerBucketByWin[paneId] && buckets.length > 0) {
      setExplorerBucket(paneId, buckets[0].id);
    }
  }, [buckets, explorerBucketByWin, paneId, setExplorerBucket]);

  useEffect(() => {
    setAddressText(activeBucket ? `/buckets/${activeBucket.name}` : '/buckets/all');
  }, [activeBucket?.id, activeBucket?.name]);

  useEffect(() => {
    if (!newBucketProviderId && providers.length > 0) {
      setNewBucketProviderId(providers[0].id);
    }
  }, [providers, newBucketProviderId]);

  useEffect(() => {
    if (activeBucket?.default_provider_id) {
      const alt = providers.find((p) => p.id !== activeBucket.default_provider_id);
      setSyncTargetProviderId(alt?.id || activeBucket.default_provider_id);
    } else if (!syncTargetProviderId && providers.length > 0) {
      setSyncTargetProviderId(providers[0].id);
    }
  }, [activeBucket?.id, activeBucket?.default_provider_id, providers]);

  const objectsQuery = useQuery({
    queryKey: ['objects', currentBucketId, filterText, includeDeleted],
    queryFn: () => {
      const p = new URLSearchParams({ limit: '200' });
      if (currentBucketId) p.set('bucket_id', currentBucketId);
      if (filterText.trim()) p.set('q', filterText.trim());
      if (includeDeleted) p.set('include_deleted', 'true');
      return apiFetch<{ items: StorageObject[] }>(`/v1/objects?${p.toString()}`);
    },
    retry: false,
  });

  const items = objectsQuery.data?.items ?? [];

  const createProjectMut = useMutation({
    mutationFn: () => {
      const name = newProjName.trim();
      const slug = name.toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-|-$/g, '') || 'default';
      return apiFetch<Project>('/v1/projects', {
        method: 'POST',
        body: JSON.stringify({ name, slug }),
      });
    },
    onSuccess: (created) => {
      setNewProjName('');
      qc.invalidateQueries({ queryKey: ['projects'] });
      onStatus(`Project "${created.name}" created.`);
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const createBucketMut = useMutation({
    mutationFn: () =>
      apiFetch<Bucket>('/v1/buckets', {
        method: 'POST',
        body: JSON.stringify({
          project_id: projects[0]?.id,
          name: newBucketName.trim(),
          visibility: newBucketVis,
          storage_class: 'WARM',
          default_provider_id: newBucketProviderId || providers[0]?.id || null,
        }),
      }),
    onSuccess: (created) => {
      setNewBucketName('');
      setExplorerBucket(paneId, created.id);
      qc.invalidateQueries({ queryKey: ['buckets'] });
      onStatus(`Bucket "${created.name}" created.`);
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const switchBucketProviderMut = useMutation({
    mutationFn: (vars: { bucketId: string; providerId: string; migrateExisting: boolean }) =>
      apiFetch(`/v1/buckets/${vars.bucketId}`, {
        method: 'PATCH',
        body: JSON.stringify({ default_provider_id: vars.providerId }),
      }).then(async () => {
        if (vars.migrateExisting) {
          return apiFetch<{ migrated_count: number; failed: Array<{ error: string }> }>(
            `/v1/buckets/${vars.bucketId}/migrate`,
            {
              method: 'POST',
              body: JSON.stringify({ target_provider_id: vars.providerId, keep_source: true }),
            }
          );
        }
        return null;
      }),
    onSuccess: async (mig) => {
      await qc.invalidateQueries({ queryKey: ['buckets'] });
      await qc.invalidateQueries({ queryKey: ['objects'] });
      if (mig) {
        onStatus(`Bucket default updated; replicated ${mig.migrated_count} object(s)${mig.failed.length ? ` (${mig.failed.length} failed)` : ''}.`, mig.failed.length > 0);
      } else {
        onStatus('Bucket default provider updated.');
      }
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const uploadMut = useMutation({
    mutationFn: async (vars: { file: File; ttlSeconds?: number }) => {
      if (!currentBucketId) throw new Error('Select or create a bucket first.');
      const fd = new FormData();
      fd.append('bucket_id', currentBucketId);
      fd.append('object_key', vars.file.name);
      if (vars.ttlSeconds) fd.append('ttl_seconds', String(vars.ttlSeconds));
      fd.append('file', vars.file);
      return apiFetch<StorageObject>(vars.ttlSeconds ? '/v1/temp' : '/v1/objects', { method: 'POST', body: fd });
    },
    onSuccess: (obj) => {
      qc.invalidateQueries({ queryKey: ['objects'] });
      qc.invalidateQueries({ queryKey: ['usage'] });
      setInspectedObjectId(obj.id);
      onStatus(`Uploaded ${obj.object_key}.`);
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const renameMut = useMutation({
    mutationFn: (vars: { id: string; newKey: string }) =>
      apiFetch<StorageObject>(`/v1/objects/${vars.id}/rename`, {
        method: 'POST',
        body: JSON.stringify({ new_key: vars.newKey }),
      }),
    onSuccess: (updated) => {
      setRenamingId(null);
      qc.invalidateQueries({ queryKey: ['objects'] });
      setInspectedObjectId(updated.id);
      onStatus(`Renamed to ${updated.object_key}.`);
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const batchDeleteMut = useMutation({
    mutationFn: (objectIds: string[]) =>
      apiFetch('/v1/batch', {
        method: 'POST',
        body: JSON.stringify({ action: 'delete', object_ids: objectIds }),
      }),
    onSuccess: () => {
      setConfirmDeleteIds(null);
      setSelectedObjectIds([]);
      qc.invalidateQueries({ queryKey: ['objects'] });
      qc.invalidateQueries({ queryKey: ['usage'] });
      onStatus('Selected object(s) moved to Trash.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const restoreMut = useMutation({
    mutationFn: (id: string) => apiFetch(`/v1/objects/${id}/restore`, { method: 'POST' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['objects'] });
      qc.invalidateQueries({ queryKey: ['usage'] });
      onStatus('Object restored.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const moveMut = useMutation({
    mutationFn: (vars: { objectIds: string[]; targetBucketId: string; cut: boolean }) =>
      apiFetch('/v1/batch', {
        method: 'POST',
        body: JSON.stringify({
          action: vars.cut ? 'move' : 'move',
          object_ids: vars.objectIds,
          target_bucket_id: vars.targetBucketId,
        }),
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['objects'] });
      onStatus('Moved selected object(s) to target bucket.');
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const copyObjectSingle = async (objId: string, targetBucketId: string, key: string) => {
    try {
      await apiFetch(`/v1/objects/${objId}/copy`, {
        method: 'POST',
        body: JSON.stringify({ target_bucket_id: targetBucketId, target_key: `copy-${key}` }),
      });
      qc.invalidateQueries({ queryKey: ['objects'] });
      onStatus('Copied object into target bucket.');
    } catch (err) {
      onStatus(getErrorMessage(err), true);
    }
  };

  const handleUppyUpload = async (file: File) => {
    if (!currentBucketId) {
      onStatus('Select a destination bucket first.', true);
      return;
    }
    const uppy = new Uppy({ autoProceed: false });
    uppy.use(Tus, {
      endpoint: '/v1/tus',
      withCredentials: true,
      chunkSize: 256 * 1024,
      retryDelays: [0, 1000, 3000],
      storeFingerprintForResuming: true,
    });
    uppy.addFile({
      name: file.name,
      type: file.type || 'application/octet-stream',
      data: file,
      meta: {
        bucket_id: currentBucketId,
        object_key: file.name,
        mime_type: file.type || 'application/octet-stream',
      },
    });
    setUppyStatus(`Uppy TUS starting ${file.name}...`);
    uppy.on('upload-progress', (_f, prog) => {
      setUppyStatus(
        `Uppy TUS: ${formatBytes(prog.bytesUploaded)} / ${formatBytes(prog.bytesTotal ?? file.size)}`
      );
    });
    uppy.on('complete', () => {
      setUppyStatus(null);
      qc.invalidateQueries({ queryKey: ['objects'] });
      qc.invalidateQueries({ queryKey: ['usage'] });
      onStatus(`Uppy TUS completed ${file.name}.`);
      uppy.destroy();
    });
    uppy.on('upload-error', (_f, err) => {
      setUppyStatus(null);
      onStatus(err.message, true);
      uppy.destroy();
    });
    await uppy.upload();
  };

  const columns = useMemo<ColumnDef<StorageObject>[]>(
    () => [
      { accessorKey: 'object_key', header: 'Key' },
      { accessorKey: 'mime_type', header: 'Type' },
      {
        accessorKey: 'size_bytes',
        header: 'Size',
        cell: (info) => <span className="tabular">{formatBytes(Number(info.getValue()))}</span>,
      },
      { accessorKey: 'storage_class', header: 'Class' },
      {
        accessorKey: 'updated_at',
        header: 'Modified',
        cell: (info) => formatDate(String(info.getValue() || '')),
      },
    ],
    []
  );

  const table = useReactTable({
    data: items,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  const rows = table.getRowModel().rows;
  const scrollParentRef = useRef<HTMLDivElement>(null);
  const rowHeight = density === 'comfortable' ? 40 : 32;
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollParentRef.current,
    estimateSize: () => rowHeight,
    overscan: 8,
  });

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }));

  const onDragEnd = (e: DragEndEvent) => {
    const activeStr = String(e.active.id);
    const overStr = e.over ? String(e.over.id) : '';
    if (!activeStr.startsWith('obj:') || !overStr.startsWith('bucket:')) return;
    const objId = activeStr.slice(4);
    const targetBucketId = overStr.slice(7);
    if (targetBucketId && targetBucketId !== currentBucketId) {
      moveMut.mutate({ objectIds: [objId], targetBucketId, cut: true });
    }
  };

  return (
    <DndContext sensors={sensors} onDragEnd={onDragEnd}>
      <div
        style={{ display: 'grid', gap: 8, outline: 'none' }}
        tabIndex={0}
        onKeyDown={(e) => {
          if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
            e.preventDefault();
            setSelectedObjectIds(items.map((o) => o.id));
          } else if (e.key === 'F2' && selectedObjectIds.length === 1) {
            const target = items.find((o) => o.id === selectedObjectIds[0]);
            if (target) {
              setRenamingId(target.id);
              setRenameValue(target.object_key);
            }
          } else if (e.key === 'Delete' && selectedObjectIds.length > 0) {
            setConfirmDeleteIds(selectedObjectIds);
          } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c' && selectedObjectIds.length > 0) {
            setClipboard({ mode: 'copy', objectIds: selectedObjectIds, bucketId: currentBucketId });
            onStatus(`Copied ${selectedObjectIds.length} object(s) to clipboard.`);
          } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'x' && selectedObjectIds.length > 0) {
            setClipboard({ mode: 'cut', objectIds: selectedObjectIds, bucketId: currentBucketId });
            onStatus(`Cut ${selectedObjectIds.length} object(s).`);
          } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'v' && clipboard && currentBucketId) {
            if (clipboard.mode === 'cut') {
              moveMut.mutate({ objectIds: clipboard.objectIds, targetBucketId: currentBucketId, cut: true });
              setClipboard(null);
            } else {
              for (const oid of clipboard.objectIds) {
                const src = items.find((i) => i.id === oid);
                void copyObjectSingle(oid, currentBucketId, src?.object_key ?? oid.slice(0, 8));
              }
            }
          }
        }}
      >
        {/* Address & Navigation Bar */}
        <div className="panel" style={{ marginBottom: 0, padding: 8, display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
          <button type="button" className="btn btn-sm" onClick={() => explorerBack(paneId)} aria-label="Back">
            <ArrowLeft size={12} />
          </button>
          <button type="button" className="btn btn-sm" onClick={() => explorerForward(paneId)} aria-label="Forward">
            <ArrowRight size={12} />
          </button>
          <form
            onSubmit={(e: FormEvent) => {
              e.preventDefault();
              const slug = addressText.replace(/^\/?buckets\//, '').trim();
              const found = buckets.find((b) => b.name === slug || b.id === slug);
              if (found) setExplorerBucket(paneId, found.id);
              else setFilterText(slug);
            }}
            style={{ flex: 1, minWidth: 180, display: 'flex', gap: 4 }}
          >
            <input
              className="input mono"
              style={{ width: '100%' }}
              value={addressText}
              onChange={(e) => setAddressText(e.target.value)}
              aria-label="Explorer address path"
            />
          </form>
          <input
            className="input"
            placeholder="Filter keys / operators..."
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
            aria-label="Filter directory"
          />
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11 }}>
            <input type="checkbox" checked={includeDeleted} onChange={(e) => setIncludeDeleted(e.target.checked)} />
            Trash
          </label>
          <button type="button" className={`btn btn-sm ${viewMode === 'details' ? 'btn-primary' : ''}`} onClick={() => setViewMode('details')}>
            <List size={12} />
          </button>
          <button type="button" className={`btn btn-sm ${viewMode === 'grid' ? 'btn-primary' : ''}`} onClick={() => setViewMode('grid')}>
            <LayoutGrid size={12} />
          </button>
        </div>

        {/* Droppable Buckets + Quick Project/Bucket Create */}
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
          {buckets.map((b) => (
            <DroppableBucketChip
              key={b.id}
              bucket={b}
              active={b.id === currentBucketId}
              onSelect={() => setExplorerBucket(paneId, b.id)}
            />
          ))}
          {projects.length === 0 ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (newProjName.trim()) createProjectMut.mutate();
              }}
              style={{ display: 'inline-flex', gap: 4, marginLeft: 'auto' }}
            >
              <input
                className="input"
                placeholder="new-project"
                value={newProjName}
                onChange={(e) => setNewProjName(e.target.value)}
                required
              />
              <button type="submit" className="btn btn-sm btn-primary" disabled={createProjectMut.isPending}>
                <FolderPlus size={12} /> Create Project
              </button>
            </form>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (newBucketName.trim()) createBucketMut.mutate();
              }}
              style={{ display: 'inline-flex', gap: 4, marginLeft: 'auto' }}
            >
              <input
                className="input"
                placeholder="new-bucket"
                value={newBucketName}
                onChange={(e) => setNewBucketName(e.target.value)}
              />
              <select
                className="select"
                value={newBucketVis}
                onChange={(e) => setNewBucketVis(e.target.value as 'private' | 'public')}
                aria-label="Bucket visibility"
              >
                <option value="private">private</option>
                <option value="public">public</option>
              </select>
              {providers.length > 0 && (
                <select
                  className="select"
                  value={newBucketProviderId}
                  onChange={(e) => setNewBucketProviderId(e.target.value)}
                  aria-label="Bucket default provider"
                >
                  {providers.map((p) => (
                    <option key={p.id} value={p.id}>{p.name} ({p.kind})</option>
                  ))}
                </select>
              )}
              <button type="submit" className="btn btn-sm">
                <FolderPlus size={12} /> Create Bucket
              </button>
            </form>
          )}
        </div>

        {activeBucket && providers.length > 0 && (
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', fontSize: 11 }}>
            <span className="muted">
              Bucket target:{' '}
              <strong className="mono">
                {providers.find((p) => p.id === activeBucket.default_provider_id)?.name ?? activeBucket.default_provider_id ?? 'auto'}
              </strong>
            </span>
            {providers.length > 1 && (
              <>
                <select
                  className="select"
                  value={syncTargetProviderId}
                  onChange={(e) => setSyncTargetProviderId(e.target.value)}
                  aria-label="Switch bucket target provider"
                >
                  {providers.map((p) => (
                    <option key={p.id} value={p.id}>{p.name} ({p.kind})</option>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={switchBucketProviderMut.isPending || !syncTargetProviderId}
                  onClick={() =>
                    switchBucketProviderMut.mutate({
                      bucketId: activeBucket.id,
                      providerId: syncTargetProviderId,
                      migrateExisting: false,
                    })
                  }
                >
                  Set Default Provider
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={switchBucketProviderMut.isPending || !syncTargetProviderId}
                  onClick={() =>
                    switchBucketProviderMut.mutate({
                      bucketId: activeBucket.id,
                      providerId: syncTargetProviderId,
                      migrateExisting: true,
                    })
                  }
                >
                  Set Default + Sync Objects
                </button>
              </>
            )}
          </div>
        )}

        {/* Action Toolbar */}
        <div className="row-actions">
          {currentBucketId && (
            <>
              <label className="btn btn-sm btn-primary">
                <Upload size={12} /> Upload File
                <input
                  type="file"
                  hidden
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) uploadMut.mutate({ file: f });
                    e.target.value = '';
                  }}
                />
              </label>
              <label className="btn btn-sm">
                <Upload size={12} /> Resumable Upload (Tus)
                <input
                  type="file"
                  hidden
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (!f) return;
                    const ctrl = new AbortController();
                    setTusTask({
                      file: f,
                      bucketId: currentBucketId,
                      progress: { status: 'uploading', confirmedBytes: 0, totalBytes: f.size },
                      controller: ctrl,
                    });
                    uploadFileResumable({
                      file: f,
                      bucketId: currentBucketId,
                      userEmail,
                      signal: ctrl.signal,
                      onProgress: (p) => setTusTask((prev) => (prev ? { ...prev, progress: p } : null)),
                    })
                      .then((res) => {
                        qc.invalidateQueries({ queryKey: ['objects'] });
                        qc.invalidateQueries({ queryKey: ['usage'] });
                        onStatus(`Resumable Tus upload completed (${formatBytes(res.confirmedBytes)}).`);
                      })
                      .catch((err) => {
                        if ((err as Error).name !== 'AbortError') onStatus(getErrorMessage(err), true);
                      });
                    e.target.value = '';
                  }}
                />
              </label>
              <label className="btn btn-sm">
                <Upload size={12} /> Uppy Tus Upload
                <input
                  type="file"
                  hidden
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void handleUppyUpload(f);
                    e.target.value = '';
                  }}
                />
              </label>
              <label className="btn btn-sm">
                <Clock size={12} /> Temp (1h)
                <input
                  type="file"
                  hidden
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) uploadMut.mutate({ file: f, ttlSeconds: 3600 });
                    e.target.value = '';
                  }}
                />
              </label>
            </>
          )}
          {selectedObjectIds.length === 1 && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                const target = items.find((i) => i.id === selectedObjectIds[0]);
                if (target) {
                  setRenamingId(target.id);
                  setRenameValue(target.object_key);
                }
              }}
            >
              <Edit3 size={12} /> Rename (F2)
            </button>
          )}
          {selectedObjectIds.length > 0 && (
            <>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setClipboard({ mode: 'cut', objectIds: selectedObjectIds, bucketId: currentBucketId });
                  onStatus(`Cut ${selectedObjectIds.length} object(s). Switch bucket and Ctrl+V to move.`);
                }}
              >
                <Scissors size={12} /> Cut
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setClipboard({ mode: 'copy', objectIds: selectedObjectIds, bucketId: currentBucketId });
                  onStatus(`Copied ${selectedObjectIds.length} object(s).`);
                }}
              >
                <Copy size={12} /> Copy
              </button>
              <button
                type="button"
                className="btn btn-sm btn-danger"
                onClick={() => setConfirmDeleteIds(selectedObjectIds)}
              >
                <Trash2 size={12} /> Delete ({selectedObjectIds.length})
              </button>
            </>
          )}
        </div>

        {uppyStatus && <div className="banner banner-ok">{uppyStatus}</div>}

        {tusTask && (
          <div className="panel" style={{ marginBottom: 0 }}>
            <div className="topbar">
              <div>
                <strong>TUS Upload: {tusTask.file.name}</strong>
                <div className="muted" style={{ fontSize: 11 }}>
                  {formatBytes(tusTask.progress.confirmedBytes)} / {formatBytes(tusTask.progress.totalBytes)} · Status: {tusTask.progress.status}
                </div>
              </div>
              <div className="row-actions">
                {tusTask.progress.status === 'uploading' && (
                  <button type="button" className="btn btn-sm" onClick={() => tusTask.controller?.abort()}>
                    Pause (37% test)
                  </button>
                )}
                {(tusTask.progress.status === 'paused' || tusTask.progress.status === 'error') && (
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={() => {
                      const ctrl = new AbortController();
                      setTusTask((prev) =>
                        prev ? { ...prev, controller: ctrl, progress: { ...prev.progress, status: 'uploading' } } : null
                      );
                      uploadFileResumable({
                        file: tusTask.file,
                        bucketId: tusTask.bucketId,
                        userEmail,
                        signal: ctrl.signal,
                        onProgress: (p) => setTusTask((prev) => (prev ? { ...prev, progress: p } : null)),
                      }).then(() => qc.invalidateQueries({ queryKey: ['objects'] }));
                    }}
                  >
                    Resume
                  </button>
                )}
                {tusTask.progress.status !== 'completed' && (
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    onClick={async () => {
                      tusTask.controller?.abort();
                      if (tusTask.progress.uploadUrl) {
                        await abortTusUpload(tusTask.progress.uploadUrl, tusCursorKey(userEmail, tusTask.bucketId, tusTask.file)).catch(() => {});
                      }
                      setTusTask(null);
                    }}
                  >
                    Cancel
                  </button>
                )}
              </div>
            </div>
          </div>
        )}

        {confirmDeleteIds && (
          <div className="banner banner-error">
            <span>Move {confirmDeleteIds.length} object(s) to Trash?</span>
            <div className="row-actions">
              <button type="button" className="btn btn-sm btn-danger" onClick={() => batchDeleteMut.mutate(confirmDeleteIds)}>
                Confirm Delete
              </button>
              <button type="button" className="btn btn-sm" onClick={() => setConfirmDeleteIds(null)}>
                Cancel
              </button>
            </div>
          </div>
        )}

        {/* Directory Content: Virtualized Details Table or Grid */}
        {viewMode === 'grid' ? (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(170px, 1fr))', gap: 8 }}>
            {items.map((obj) => {
              const sel = selectedObjectIds.includes(obj.id);
              return (
                <div
                  key={obj.id}
                  className="panel"
                  style={{
                    marginBottom: 0,
                    cursor: 'pointer',
                    borderColor: sel ? 'var(--cobalt)' : undefined,
                    background: sel ? 'var(--selection)' : undefined,
                  }}
                  onClick={() => {
                    setSelectedObjectIds([obj.id]);
                    setInspectedObjectId(obj.id);
                  }}
                >
                  <div className="mono" style={{ fontSize: 12, fontWeight: 600, wordBreak: 'break-all' }}>{obj.object_key}</div>
                  <div className="muted" style={{ fontSize: 11 }}>{obj.mime_type}</div>
                  <div className="tabular muted" style={{ fontSize: 11 }}>{formatBytes(obj.size_bytes)}</div>
                </div>
              );
            })}
          </div>
        ) : (
          <div
            ref={scrollParentRef}
            className="panel"
            style={{ marginBottom: 0, padding: 0, maxHeight: 380, overflow: 'auto' }}
          >
            {rows.length === 0 ? (
              <div className="muted" style={{ padding: 14 }}>
                No objects stored in this view yet. Drag files onto another bucket chip or upload above.
              </div>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    {table.getHeaderGroups().map((hg) => (
                      <tr key={hg.id}>
                        {hg.headers.map((h) => (
                          <th
                            key={h.id}
                            style={{ cursor: 'pointer', whiteSpace: 'nowrap' }}
                            onClick={h.column.getToggleSortingHandler()}
                          >
                            {flexRender(h.column.columnDef.header, h.getContext())}
                          </th>
                        ))}
                        <th style={{ width: 96 }}>Actions</th>
                      </tr>
                    ))}
                  </thead>
                  <tbody>
                    <tr style={{ height: virtualizer.getVirtualItems()[0]?.start ?? 0 }} />
                    {virtualizer.getVirtualItems().map((vRow) => {
                      const row = rows[vRow.index];
                      const obj = row.original;
                      const selected = selectedObjectIds.includes(obj.id);
                      const isDeleted = Boolean(obj.is_deleted);
                      return (
                        <DraggableRow
                          key={obj.id}
                          id={obj.id}
                          selected={selected}
                          style={{ height: rowHeight, cursor: 'pointer' }}
                          onClick={(e) => {
                            if (e.ctrlKey || e.metaKey) {
                              setSelectedObjectIds(
                                selected ? selectedObjectIds.filter((id) => id !== obj.id) : [...selectedObjectIds, obj.id]
                              );
                            } else {
                              setSelectedObjectIds([obj.id]);
                            }
                            setInspectedObjectId(obj.id);
                          }}
                        >
                          <td className="mono" style={{ whiteSpace: 'nowrap' }}>
                            {renamingId === obj.id ? (
                              <form
                                onSubmit={(e) => {
                                  e.preventDefault();
                                  if (renameValue.trim()) renameMut.mutate({ id: obj.id, newKey: renameValue.trim() });
                                }}
                                onClick={(e) => e.stopPropagation()}
                              >
                                <input
                                  autoFocus
                                  className="input"
                                  value={renameValue}
                                  onChange={(e) => setRenameValue(e.target.value)}
                                  onBlur={() => setRenamingId(null)}
                                />
                              </form>
                            ) : (
                              obj.object_key
                            )}
                          </td>
                          <td style={{ whiteSpace: 'nowrap' }}>{obj.mime_type}</td>
                          <td className="tabular" style={{ whiteSpace: 'nowrap' }}>{formatBytes(obj.size_bytes)}</td>
                          <td><span className="badge badge-cobalt">{obj.storage_class}</span></td>
                          <td className="tabular" style={{ whiteSpace: 'nowrap' }}>{formatDate(obj.updated_at || obj.created_at)}</td>
                          <td onClick={(e) => e.stopPropagation()}>
                            <div className="row-actions">
                              {isDeleted ? (
                                <button type="button" className="btn btn-sm" onClick={() => restoreMut.mutate(obj.id)}>
                                  <RotateCcw size={11} /> Restore
                                </button>
                              ) : (
                                <a className="btn btn-sm" href={`/v1/objects/${obj.id}/download`} aria-label={`Download ${obj.object_key}`}>
                                  <Download size={11} />
                                </a>
                              )}
                            </div>
                          </td>
                        </DraggableRow>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </DndContext>
  );
}

export function ExplorerApp({
  winId,
  userEmail,
  projects,
  buckets,
  providers,
  onStatus,
}: ExplorerAppProps) {
  const [dualPane, setDualPane] = useState(false);

  return (
    <div style={{ display: 'grid', gap: 8 }}>
      <div className="topbar">
        <div>
          <strong>STOWPOST Explorer</strong>
          <span className="muted" style={{ marginLeft: 8, fontSize: 11 }}>
            Multi-select · Drag between buckets · F2 Rename · Ctrl+C/X/V
          </span>
        </div>
        <button
          type="button"
          className={`btn btn-sm ${dualPane ? 'btn-primary' : ''}`}
          onClick={() => setDualPane((d) => !d)}
        >
          <Columns2 size={12} /> {dualPane ? 'Single Pane' : 'Dual Pane'}
        </button>
      </div>

      <div className={dualPane ? 'split-2' : undefined} style={{ gap: 12 }}>
        <ExplorerPane
          paneId={`${winId}:left`}
          userEmail={userEmail}
          projects={projects}
          buckets={buckets}
          providers={providers}
          onStatus={onStatus}
        />
        {dualPane && (
          <ExplorerPane
            paneId={`${winId}:right`}
            userEmail={userEmail}
            projects={projects}
            buckets={buckets}
            providers={providers}
            onStatus={onStatus}
          />
        )}
      </div>
    </div>
  );
}
