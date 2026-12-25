import Editor, { loader } from '@monaco-editor/react';
import * as monaco from 'monaco-editor';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Code2, Globe, Save, SplitSquareHorizontal } from 'lucide-react';
import { useEffect, useState } from 'react';
import { apiFetch, getErrorMessage, SiteRecord, StorageObject } from '../api';
import { useWorkspaceStore } from '../store/workspaceStore';

// Self-hosted Monaco bundle (no external CDN requests)
loader.config({ monaco });

function detectLanguage(filename: string): string {
  const lower = filename.toLowerCase();
  if (lower.endsWith('.html') || lower.endsWith('.htm')) return 'html';
  if (lower.endsWith('.css')) return 'css';
  if (lower.endsWith('.js')) return 'javascript';
  if (lower.endsWith('.ts') || lower.endsWith('.tsx')) return 'typescript';
  if (lower.endsWith('.json')) return 'json';
  if (lower.endsWith('.yaml') || lower.endsWith('.yml')) return 'yaml';
  if (lower.endsWith('.md')) return 'markdown';
  return 'plaintext';
}

const DEFAULT_HTML = `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>STOWPOST Hosted Static Site</title>
</head>
<body>
  <h1>STOWPOST Site</h1>
  <p>Edit this HTML and click Deploy to Site to publish an immutable release.</p>
</body>
</html>
`;

export function CodeEditorApp({
  initialObjectId,
  sites,
  onStatus,
}: {
  initialObjectId?: string | null;
  sites: SiteRecord[];
  onStatus: (msg: string, isError?: boolean) => void;
}) {
  const qc = useQueryClient();
  const theme = useWorkspaceStore((s) => s.theme);

  const [selectedObjId, setSelectedObjId] = useState(initialObjectId || '');
  const [content, setContent] = useState(DEFAULT_HTML);
  const [loadedVersionId, setLoadedVersionId] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [conflictBanner, setConflictBanner] = useState<string | null>(null);
  const [filename, setFilename] = useState('index.html');
  const [targetSiteId, setTargetSiteId] = useState(sites[0]?.id ?? '');
  const [minimap, setMinimap] = useState(false);
  const [previewSplit, setPreviewSplit] = useState(false);

  const objectsQuery = useQuery({
    queryKey: ['editor-text-objects'],
    queryFn: () => apiFetch<{ items: StorageObject[] }>('/v1/objects?limit=50'),
  });

  useEffect(() => {
    if (initialObjectId) setSelectedObjId(initialObjectId);
  }, [initialObjectId]);

  useEffect(() => {
    if (!targetSiteId && sites.length > 0) setTargetSiteId(sites[0].id);
  }, [sites, targetSiteId]);

  const loadObjectText = async (objId: string) => {
    if (!objId) return;
    try {
      const res = await apiFetch<{
        object_id: string;
        object_key: string;
        version_id: string;
        content: string;
      }>(`/v1/objects/${objId}/content`);
      setContent(res.content);
      setLoadedVersionId(res.version_id);
      setFilename(res.object_key);
      setDirty(false);
      setConflictBanner(null);
    } catch (err) {
      onStatus(getErrorMessage(err), true);
    }
  };

  useEffect(() => {
    if (selectedObjId) void loadObjectText(selectedObjId);
  }, [selectedObjId]);

  const saveObject = async (forceOverwrite = false) => {
    if (!selectedObjId) {
      onStatus('Select an object or use Deploy to Static Site below.', true);
      return;
    }
    try {
      const res = await apiFetch<StorageObject & { current_version_id?: string }>(
        `/v1/objects/${selectedObjId}/content`,
        {
          method: 'PUT',
          body: JSON.stringify({
            content,
            expected_version_id: forceOverwrite ? null : loadedVersionId,
          }),
        }
      );
      setLoadedVersionId(res.current_version_id ?? null);
      setDirty(false);
      setConflictBanner(null);
      qc.invalidateQueries({ queryKey: ['objects'] });
      onStatus(`Saved ${filename}.`);
    } catch (err) {
      const msg = getErrorMessage(err);
      if (msg.includes('expected_version_id') || msg.includes('Concurrent')) {
        setConflictBanner('Remote version changed since you opened this file. Reload or Force Save.');
      }
      onStatus(msg, true);
    }
  };

  const deployToSite = async () => {
    if (!targetSiteId) {
      onStatus('Create a site in Sites & Domains first.', true);
      return;
    }
    try {
      const dep = await apiFetch<{ version_number: number }>(`/v1/sites/${targetSiteId}/files-deploy`, {
        method: 'POST',
        body: JSON.stringify({ files: { [filename || 'index.html']: content } }),
      });
      qc.invalidateQueries({ queryKey: ['sites'] });
      qc.invalidateQueries({ queryKey: ['deployments'] });
      onStatus(`Published ${filename} as site release v${dep.version_number}.`);
    } catch (err) {
      onStatus(getErrorMessage(err), true);
    }
  };

  return (
    <div style={{ display: 'grid', gap: 8 }}>
      <div className="panel" style={{ marginBottom: 0, padding: 8, display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
        <Code2 size={14} />
        <select
          className="select"
          value={selectedObjId}
          onChange={(e) => setSelectedObjId(e.target.value)}
          aria-label="Open stored object"
        >
          <option value="">Scratchpad (index.html)</option>
          {(objectsQuery.data?.items ?? []).map((o) => (
            <option key={o.id} value={o.id}>
              {o.object_key} ({o.mime_type})
            </option>
          ))}
        </select>
        <input
          className="input mono"
          value={filename}
          onChange={(e) => setFilename(e.target.value)}
          aria-label="Active filename"
        />
        {dirty && <span className="badge badge-warn">Unsaved</span>}
        <button type="button" className="btn btn-sm btn-primary" onClick={() => void saveObject(false)} disabled={!selectedObjId}>
          <Save size={12} /> Save Object
        </button>
        <button type="button" className="btn btn-sm" onClick={() => setPreviewSplit((p) => !p)}>
          <SplitSquareHorizontal size={12} /> {previewSplit ? 'Hide Preview' : 'Live HTML Preview'}
        </button>
        <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11 }}>
          <input type="checkbox" checked={minimap} onChange={(e) => setMinimap(e.target.checked)} />
          Minimap
        </label>
        {sites.length > 0 && (
          <div style={{ display: 'inline-flex', gap: 4, marginLeft: 'auto', alignItems: 'center' }}>
            <select
              className="select"
              value={targetSiteId}
              onChange={(e) => setTargetSiteId(e.target.value)}
              aria-label="Target website"
            >
              {sites.map((s) => (
                <option key={s.id} value={s.id}>{s.name} ({s.slug})</option>
              ))}
            </select>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => void deployToSite()}>
              <Globe size={12} /> Deploy to Site
            </button>
          </div>
        )}
      </div>

      {conflictBanner && (
        <div className="banner banner-error">
          <span>{conflictBanner}</span>
          <div className="row-actions">
            <button type="button" className="btn btn-sm" onClick={() => void loadObjectText(selectedObjId)}>
              Reload Remote
            </button>
            <button type="button" className="btn btn-sm btn-danger" onClick={() => void saveObject(true)}>
              Overwrite Remote
            </button>
          </div>
        </div>
      )}

      <div className={previewSplit ? 'split-2' : undefined}>
        <div style={{ border: '1px solid var(--border)', borderRadius: 4, overflow: 'hidden', height: 380 }}>
          <Editor
            height="380px"
            language={detectLanguage(filename)}
            theme={theme === 'dark' ? 'vs-dark' : 'vs'}
            value={content}
            onChange={(val) => {
              setContent(val ?? '');
              setDirty(true);
            }}
            options={{
              minimap: { enabled: minimap },
              fontSize: 12,
              lineNumbers: 'on',
              wordWrap: 'on',
              tabSize: 2,
              automaticLayout: true,
            }}
          />
        </div>
        {previewSplit && (
          <iframe
            title="HTML Sandbox Preview"
            sandbox=""
            srcDoc={content}
            style={{ width: '100%', height: 380, border: '1px solid var(--border)', borderRadius: 4, background: '#fff' }}
          />
        )}
      </div>
    </div>
  );
}
