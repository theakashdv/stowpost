import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Play, Plug, Plus, Workflow } from 'lucide-react';
import { FormEvent, useState } from 'react';
import {
  apiFetch,
  asArray,
  formatDate,
  getErrorMessage,
  PluginRecord,
  WorkflowRecord,
  WorkflowRunRecord,
} from '../api';

interface WorkflowsPluginsViewProps {
  onStatus: (msg: string, isError?: boolean) => void;
}

export function WorkflowsPluginsView({ onStatus }: WorkflowsPluginsViewProps) {
  const qc = useQueryClient();

  const [wfName, setWfName] = useState('');
  const [eventType, setEventType] = useState('object.uploaded');
  const [bucketFilter, setBucketFilter] = useState('');
  const [conditionsJson, setConditionsJson] = useState('{"mime_prefix": "image/"}');
  const [actionsJson, setActionsJson] = useState('[{"type": "add_tag", "tag": "media"}]');
  const [selectedWfId, setSelectedWfId] = useState('');

  const [pluginName, setPluginName] = useState('');
  const [pluginVersion, setPluginVersion] = useState('1.0.0');
  const [pluginCategory, setPluginCategory] = useState('transformer');
  const [manifestJson, setManifestJson] = useState('{"entrypoint": "plugin:Plugin", "capabilities": ["on_event"]}');
  const [configJson, setConfigJson] = useState('{}');

  const workflowsQuery = useQuery({
    queryKey: ['workflows'],
    queryFn: async () =>
      asArray(await apiFetch<WorkflowRecord[] | { items: WorkflowRecord[] }>('/v1/workflows')),
    retry: false,
  });

  const runsQuery = useQuery({
    queryKey: ['workflow-runs', selectedWfId],
    queryFn: async () => {
      const path = selectedWfId ? `/v1/workflows/${selectedWfId}/runs` : '/v1/workflows/runs';
      return asArray(await apiFetch<WorkflowRunRecord[] | { items: WorkflowRunRecord[] }>(path));
    },
    retry: false,
  });

  const pluginsQuery = useQuery({
    queryKey: ['plugins'],
    queryFn: async () =>
      asArray(await apiFetch<PluginRecord[] | { items: PluginRecord[] }>('/v1/plugins')),
    retry: false,
  });

  const createWorkflowMut = useMutation({
    mutationFn: async () => {
      let conditions: unknown;
      let actions: unknown;
      try {
        conditions = JSON.parse(conditionsJson || '{}');
      } catch {
        throw new Error('Conditions must be valid JSON');
      }
      try {
        actions = JSON.parse(actionsJson || '[]');
      } catch {
        throw new Error('Actions must be valid JSON array');
      }
      return apiFetch<WorkflowRecord>('/v1/workflows', {
        method: 'POST',
        body: JSON.stringify({
          name: wfName.trim(),
          event_type: eventType.trim(),
          bucket_filter: bucketFilter.trim() || null,
          conditions,
          actions,
          is_enabled: true,
        }),
      });
    },
    onSuccess: async (created) => {
      setWfName('');
      onStatus(`Created workflow "${created.name}".`);
      await qc.invalidateQueries({ queryKey: ['workflows'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const triggerDryRunMut = useMutation({
    mutationFn: async (workflowId: string) =>
      apiFetch(`/v1/workflows/${workflowId}/test`, {
        method: 'POST',
        body: JSON.stringify({ dry_run: true }),
      }),
    onSuccess: async () => {
      onStatus('Workflow dry-run evaluated.');
      await qc.invalidateQueries({ queryKey: ['workflow-runs'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const registerPluginMut = useMutation({
    mutationFn: async () => {
      let manifest: unknown;
      let config: unknown;
      try {
        manifest = JSON.parse(manifestJson || '{}');
      } catch {
        throw new Error('Manifest must be valid JSON');
      }
      try {
        config = JSON.parse(configJson || '{}');
      } catch {
        throw new Error('Config must be valid JSON');
      }
      return apiFetch<PluginRecord>('/v1/plugins', {
        method: 'POST',
        body: JSON.stringify({
          name: pluginName.trim(),
          version: pluginVersion.trim() || '1.0.0',
          category: pluginCategory.trim(),
          manifest,
          config,
          is_enabled: true,
        }),
      });
    },
    onSuccess: async (created) => {
      setPluginName('');
      onStatus(`Registered plugin "${created.name}".`);
      await qc.invalidateQueries({ queryKey: ['plugins'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const testPluginMut = useMutation({
    mutationFn: async (pluginId: string) =>
      apiFetch(`/v1/plugins/${pluginId}/test`, { method: 'POST' }),
    onSuccess: async () => {
      onStatus('Plugin health check completed.');
      await qc.invalidateQueries({ queryKey: ['plugins'] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const workflows = workflowsQuery.data ?? [];
  const runs = runsQuery.data ?? [];
  const plugins = pluginsQuery.data ?? [];

  const handleCreateWorkflow = (e: FormEvent) => {
    e.preventDefault();
    if (!wfName.trim()) return;
    createWorkflowMut.mutate();
  };

  const handleRegisterPlugin = (e: FormEvent) => {
    e.preventDefault();
    if (!pluginName.trim()) return;
    registerPluginMut.mutate();
  };

  return (
    <div className="split-grid">
      <div>
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">
              <Workflow size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
              Automation Workflows ({workflows.length})
            </h2>
          </div>

          <form onSubmit={handleCreateWorkflow} style={{ display: 'grid', gap: 10, marginBottom: 14 }}>
            <div className="form-grid">
              <label className="field">
                <span className="metric-label">Workflow Name</span>
                <input
                  className="input"
                  placeholder="auto-tag-images"
                  value={wfName}
                  onChange={(e) => setWfName(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span className="metric-label">Event Type</span>
                <select className="select" value={eventType} onChange={(e) => setEventType(e.target.value)}>
                  <option value="object.uploaded">object.uploaded</option>
                  <option value="object.deleted">object.deleted</option>
                  <option value="object.restored">object.restored</option>
                  <option value="site.deployed">site.deployed</option>
                  <option value="sync.completed">sync.completed</option>
                </select>
              </label>
              <label className="field">
                <span className="metric-label">Bucket Filter (Optional)</span>
                <input
                  className="input"
                  placeholder="bucket name or ID"
                  value={bucketFilter}
                  onChange={(e) => setBucketFilter(e.target.value)}
                />
              </label>
            </div>
            <label className="field">
              <span className="metric-label">Conditions (JSON)</span>
              <textarea
                className="textarea"
                rows={2}
                value={conditionsJson}
                onChange={(e) => setConditionsJson(e.target.value)}
              />
            </label>
            <label className="field">
              <span className="metric-label">Actions (JSON Array)</span>
              <textarea
                className="textarea"
                rows={2}
                value={actionsJson}
                onChange={(e) => setActionsJson(e.target.value)}
              />
            </label>
            <div>
              <button type="submit" className="btn btn-primary" disabled={createWorkflowMut.isPending}>
                <Plus size={14} /> {createWorkflowMut.isPending ? 'Creating...' : 'Create Workflow'}
              </button>
            </div>
          </form>

          {workflowsQuery.isError ? (
            <div className="banner banner-error" role="alert">
              {getErrorMessage(workflowsQuery.error)}
            </div>
          ) : workflows.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>No declarative workflows configured.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Event</th>
                    <th>Status</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {workflows.map((wf) => (
                    <tr key={wf.id}>
                      <td>
                        <strong>{wf.name}</strong>
                        {wf.bucket_filter && <div className="mono muted">bucket: {wf.bucket_filter}</div>}
                      </td>
                      <td className="mono">{wf.event_type}</td>
                      <td>
                        <span className={`badge ${wf.is_enabled ? 'badge-ok' : 'badge-warn'}`}>
                          {wf.is_enabled ? 'enabled' : 'disabled'}
                        </span>
                      </td>
                      <td className="row-actions">
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => setSelectedWfId(selectedWfId === wf.id ? '' : wf.id)}
                        >
                          {selectedWfId === wf.id ? 'All Runs' : 'Runs'}
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={triggerDryRunMut.isPending}
                          onClick={() => triggerDryRunMut.mutate(wf.id)}
                        >
                          <Play size={12} /> Dry Run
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
            <h2 className="panel-title">Recent Workflow Runs ({runs.length})</h2>
          </div>
          {runsQuery.isError ? (
            <div className="muted" style={{ fontSize: 13 }}>
              Workflow run history unavailable ({getErrorMessage(runsQuery.error)}).
            </div>
          ) : runs.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>No workflow executions recorded yet.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Workflow</th>
                    <th>Status</th>
                    <th>Event ID</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.slice(0, 20).map((run) => (
                    <tr key={run.id}>
                      <td className="mono">{formatDate(run.created_at)}</td>
                      <td className="mono">{run.workflow_id.slice(0, 8)}</td>
                      <td>
                        <span
                          className={`badge ${
                            run.status === 'completed'
                              ? 'badge-ok'
                              : run.status === 'failed'
                              ? 'badge-danger'
                              : 'badge-cobalt'
                          }`}
                        >
                          {run.status}
                        </span>
                      </td>
                      <td className="mono">{run.event_id}</td>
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
          <h2 className="panel-title">
            <Plug size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
            Plugin Registry ({plugins.length})
          </h2>
        </div>

        <form onSubmit={handleRegisterPlugin} style={{ display: 'grid', gap: 10, marginBottom: 14 }}>
          <div className="form-grid">
            <label className="field">
              <span className="metric-label">Plugin Name</span>
              <input
                className="input"
                placeholder="exif-metadata-extractor"
                value={pluginName}
                onChange={(e) => setPluginName(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span className="metric-label">Version</span>
              <input
                className="input"
                value={pluginVersion}
                onChange={(e) => setPluginVersion(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span className="metric-label">Category</span>
              <select className="select" value={pluginCategory} onChange={(e) => setPluginCategory(e.target.value)}>
                <option value="transformer">transformer</option>
                <option value="storage">storage</option>
                <option value="webhook">webhook</option>
                <option value="indexer">indexer</option>
                <option value="policy">policy</option>
              </select>
            </label>
          </div>
          <label className="field">
            <span className="metric-label">Manifest (JSON)</span>
            <textarea
              className="textarea"
              rows={2}
              value={manifestJson}
              onChange={(e) => setManifestJson(e.target.value)}
            />
          </label>
          <label className="field">
            <span className="metric-label">Config (JSON)</span>
            <textarea
              className="textarea"
              rows={2}
              value={configJson}
              onChange={(e) => setConfigJson(e.target.value)}
            />
          </label>
          <div>
            <button type="submit" className="btn btn-primary" disabled={registerPluginMut.isPending}>
              <Plus size={14} /> {registerPluginMut.isPending ? 'Registering...' : 'Register Plugin'}
            </button>
          </div>
        </form>

        {pluginsQuery.isError ? (
          <div className="banner banner-error" role="alert">
            {getErrorMessage(pluginsQuery.error)}
          </div>
        ) : plugins.length === 0 ? (
          <p className="muted" style={{ margin: 0 }}>No plugins registered in this workspace.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Plugin</th>
                  <th>Category</th>
                  <th>Version</th>
                  <th>Health</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {plugins.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <strong>{p.name}</strong>
                      <div className="mono muted">{p.is_enabled ? 'enabled' : 'disabled'}</div>
                    </td>
                    <td><span className="badge">{p.category}</span></td>
                    <td className="mono">{p.version}</td>
                    <td>
                      <span
                        className={`badge ${
                          p.health_status === 'healthy' || p.health_status === 'ok'
                            ? 'badge-ok'
                            : p.health_status === 'unavailable' || p.health_status === 'error'
                            ? 'badge-danger'
                            : 'badge-warn'
                        }`}
                      >
                        {p.health_status}
                      </span>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={testPluginMut.isPending}
                        onClick={() => testPluginMut.mutate(p.id)}
                      >
                        Test
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
