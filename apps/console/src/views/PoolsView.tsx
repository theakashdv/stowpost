import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Layers, Plus, Server } from 'lucide-react';
import { FormEvent, useEffect, useState } from 'react';
import {
  apiFetch,
  asArray,
  formatBytes,
  formatDate,
  getErrorMessage,
  PlacementDecision,
  PoolMember,
  StoragePool,
  StorageProvider,
} from '../api';

interface PoolsViewProps {
  providers: StorageProvider[];
  onStatus: (msg: string, isError?: boolean) => void;
}

export function PoolsView({ providers, onStatus }: PoolsViewProps) {
  const qc = useQueryClient();
  const [selectedPoolId, setSelectedPoolId] = useState<string>('');

  const [poolName, setPoolName] = useState('');
  const [purpose, setPurpose] = useState('general');
  const [storageClass, setStorageClass] = useState('WARM');
  const [replicationCount, setReplicationCount] = useState('1');
  const [readPref, setReadPref] = useState('lowest_latency');
  const [writePref, setWritePref] = useState('highest_priority');
  const [minFreeBytes, setMinFreeBytes] = useState('0');

  const [memberProviderId, setMemberProviderId] = useState('');
  const [priority, setPriority] = useState('100');
  const [weight, setWeight] = useState('100');
  const [storageCost, setStorageCost] = useState('0');
  const [transferCost, setTransferCost] = useState('0');
  const [maintenanceMode, setMaintenanceMode] = useState(false);

  const poolsQuery = useQuery({
    queryKey: ['pools'],
    queryFn: async () => asArray(await apiFetch<StoragePool[] | { items: StoragePool[] }>('/v1/pools')),
    retry: false,
  });

  const pools = poolsQuery.data ?? [];

  useEffect(() => {
    if (!selectedPoolId && pools.length > 0) {
      setSelectedPoolId(pools[0].id);
    }
  }, [pools, selectedPoolId]);

  useEffect(() => {
    if (!memberProviderId && providers.length > 0) {
      setMemberProviderId(providers[0].id);
    }
  }, [providers, memberProviderId]);

  const activePool = pools.find((p) => p.id === selectedPoolId) ?? null;

  const membersQuery = useQuery({
    queryKey: ['pool-members', activePool?.id],
    queryFn: async () =>
      asArray(
        await apiFetch<PoolMember[] | { items: PoolMember[] }>(
          `/v1/pools/${activePool!.id}/members`
        )
      ),
    enabled: Boolean(activePool?.id),
    retry: false,
  });

  const decisionsQuery = useQuery({
    queryKey: ['pool-decisions', activePool?.id],
    queryFn: async () =>
      asArray(
        await apiFetch<PlacementDecision[] | { items: PlacementDecision[] }>(
          `/v1/pools/${activePool!.id}/decisions`
        )
      ),
    enabled: Boolean(activePool?.id),
    retry: false,
  });

  const createPoolMut = useMutation({
    mutationFn: async () =>
      apiFetch<StoragePool>('/v1/pools', {
        method: 'POST',
        body: JSON.stringify({
          name: poolName.trim(),
          purpose: purpose.trim() || 'general',
          storage_class: storageClass,
          replication_count: Number(replicationCount) || 1,
          min_free_bytes: Number(minFreeBytes) || 0,
          read_preference: readPref,
          write_preference: writePref,
        }),
      }),
    onSuccess: async (created) => {
      setPoolName('');
      onStatus(`Created storage pool "${created.name}".`);
      await qc.invalidateQueries({ queryKey: ['pools'] });
      if (created?.id) setSelectedPoolId(created.id);
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const addMemberMut = useMutation({
    mutationFn: async () =>
      apiFetch(`/v1/pools/${activePool!.id}/members`, {
        method: 'POST',
        body: JSON.stringify({
          provider_id: memberProviderId,
          priority: Number(priority) || 100,
          weight: Number(weight) || 100,
          storage_cost_per_gb: Number(storageCost) || 0,
          transfer_cost_per_gb: Number(transferCost) || 0,
          maintenance_mode: maintenanceMode,
        }),
      }),
    onSuccess: async () => {
      onStatus('Pool member added / updated.');
      await qc.invalidateQueries({ queryKey: ['pool-members', activePool?.id] });
    },
    onError: (err) => onStatus(getErrorMessage(err), true),
  });

  const handleCreatePool = (e: FormEvent) => {
    e.preventDefault();
    if (!poolName.trim()) return;
    createPoolMut.mutate();
  };

  const handleAddMember = (e: FormEvent) => {
    e.preventDefault();
    if (!activePool || !memberProviderId) return;
    addMemberMut.mutate();
  };

  const providerById = new Map(providers.map((p) => [p.id, p]));

  return (
    <>
      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">Create Storage Pool</h2>
        </div>
        <form onSubmit={handleCreatePool} className="form-grid">
          <label className="field">
            <span className="metric-label">Pool Name</span>
            <input
              className="input"
              placeholder="e.g. primary-warm"
              value={poolName}
              onChange={(e) => setPoolName(e.target.value)}
              required
            />
          </label>
          <label className="field">
            <span className="metric-label">Purpose</span>
            <input
              className="input"
              value={purpose}
              onChange={(e) => setPurpose(e.target.value)}
            />
          </label>
          <label className="field">
            <span className="metric-label">Storage Class</span>
            <select className="select" value={storageClass} onChange={(e) => setStorageClass(e.target.value)}>
              <option value="HOT">HOT</option>
              <option value="WARM">WARM</option>
              <option value="COLD">COLD</option>
              <option value="TEMP">TEMP</option>
              <option value="PRIVATE">PRIVATE</option>
              <option value="BACKUP">BACKUP</option>
            </select>
          </label>
          <label className="field">
            <span className="metric-label">Replicas</span>
            <input
              className="input"
              type="number"
              min={1}
              max={5}
              value={replicationCount}
              onChange={(e) => setReplicationCount(e.target.value)}
            />
          </label>
          <label className="field">
            <span className="metric-label">Read Preference</span>
            <select className="select" value={readPref} onChange={(e) => setReadPref(e.target.value)}>
              <option value="lowest_latency">lowest_latency</option>
              <option value="highest_priority">highest_priority</option>
              <option value="lowest_cost">lowest_cost</option>
            </select>
          </label>
          <label className="field">
            <span className="metric-label">Write Preference</span>
            <select className="select" value={writePref} onChange={(e) => setWritePref(e.target.value)}>
              <option value="highest_priority">highest_priority</option>
              <option value="most_free_space">most_free_space</option>
              <option value="lowest_cost">lowest_cost</option>
            </select>
          </label>
          <label className="field">
            <span className="metric-label">Min Free Bytes</span>
            <input
              className="input"
              type="number"
              min={0}
              value={minFreeBytes}
              onChange={(e) => setMinFreeBytes(e.target.value)}
            />
          </label>
          <div>
            <button type="submit" className="btn btn-primary" disabled={createPoolMut.isPending}>
              <Plus size={14} /> {createPoolMut.isPending ? 'Creating...' : 'Create Pool'}
            </button>
          </div>
        </form>
      </div>

      {poolsQuery.isError && (
        <div className="banner banner-error" role="alert">
          Unable to load storage pools: {getErrorMessage(poolsQuery.error)}
        </div>
      )}

      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">
            <Layers size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
            Storage Pools ({pools.length})
          </h2>
        </div>
        {pools.length === 0 ? (
          <p className="muted" style={{ margin: 0 }}>
            No storage pools configured yet.
          </p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Class</th>
                  <th>Purpose</th>
                  <th>Replicas</th>
                  <th>Read / Write Policy</th>
                  <th>Min Free</th>
                  <th>Select</th>
                </tr>
              </thead>
              <tbody>
                {pools.map((pool) => {
                  const selected = pool.id === activePool?.id;
                  return (
                    <tr key={pool.id} aria-selected={selected}>
                      <td>
                        <strong>{pool.name}</strong>
                        <div className="mono muted">{pool.id.slice(0, 8)}</div>
                      </td>
                      <td><span className="badge badge-cobalt">{pool.storage_class}</span></td>
                      <td>{pool.purpose}</td>
                      <td>{pool.replication_count}</td>
                      <td className="mono">{pool.read_preference} / {pool.write_preference}</td>
                      <td>{formatBytes(pool.min_free_bytes)}</td>
                      <td>
                        <button
                          type="button"
                          className={`btn btn-sm ${selected ? 'btn-primary' : ''}`}
                          onClick={() => setSelectedPoolId(pool.id)}
                        >
                          {selected ? 'Selected' : 'Inspect Pool'}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {activePool && (
        <div className="split-grid">
          <div className="panel">
            <div className="panel-header">
              <h2 className="panel-title">
                <Server size={15} style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
                Pool Members — {activePool.name}
              </h2>
            </div>

            {providers.length > 0 && (
              <form onSubmit={handleAddMember} className="form-grid" style={{ marginBottom: 14 }}>
                <label className="field">
                  <span className="metric-label">Provider</span>
                  <select
                    className="select"
                    value={memberProviderId}
                    onChange={(e) => setMemberProviderId(e.target.value)}
                  >
                    {providers.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({p.kind})
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span className="metric-label">Priority</span>
                  <input className="input" type="number" value={priority} onChange={(e) => setPriority(e.target.value)} />
                </label>
                <label className="field">
                  <span className="metric-label">Weight</span>
                  <input className="input" type="number" value={weight} onChange={(e) => setWeight(e.target.value)} />
                </label>
                <label className="field">
                  <span className="metric-label">Storage $/GB</span>
                  <input className="input" type="number" step="0.001" value={storageCost} onChange={(e) => setStorageCost(e.target.value)} />
                </label>
                <label className="field">
                  <span className="metric-label">Transfer $/GB</span>
                  <input className="input" type="number" step="0.001" value={transferCost} onChange={(e) => setTransferCost(e.target.value)} />
                </label>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, paddingBottom: 6 }}>
                  <input type="checkbox" checked={maintenanceMode} onChange={(e) => setMaintenanceMode(e.target.checked)} />
                  <span>Maintenance</span>
                </label>
                <div>
                  <button type="submit" className="btn btn-primary" disabled={addMemberMut.isPending}>
                    {addMemberMut.isPending ? 'Saving...' : 'Attach / Update Member'}
                  </button>
                </div>
              </form>
            )}

            {membersQuery.isError ? (
              <div className="banner banner-error" role="alert">
                {getErrorMessage(membersQuery.error)}
              </div>
            ) : !(membersQuery.data?.length) ? (
              <p className="muted" style={{ margin: 0 }}>No providers attached to this pool yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Provider</th>
                      <th>Priority / Weight</th>
                      <th>Latency</th>
                      <th>Cost ($/GB)</th>
                      <th>State</th>
                    </tr>
                  </thead>
                  <tbody>
                    {membersQuery.data.map((m) => {
                      const prov = providerById.get(m.provider_id);
                      const isMaint = Boolean(m.maintenance_mode);
                      return (
                        <tr key={`${m.pool_id}:${m.provider_id}`}>
                          <td>
                            <strong>{m.provider_name || prov?.name || m.provider_id}</strong>
                            <div className="mono muted">{m.provider_kind || prov?.kind || ''}</div>
                          </td>
                          <td className="mono">{m.priority} / {m.weight}</td>
                          <td className="mono">{Number(m.avg_latency_ms || 0).toFixed(1)} ms</td>
                          <td className="mono">{m.storage_cost_per_gb} / {m.transfer_cost_per_gb}</td>
                          <td>
                            <span className={`badge ${isMaint ? 'badge-warn' : 'badge-ok'}`}>
                              {isMaint ? 'maintenance' : 'active'}
                            </span>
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
              <h2 className="panel-title">Placement Decisions — {activePool.name}</h2>
            </div>
            {decisionsQuery.isError ? (
              <div className="banner banner-error" role="alert">
                {getErrorMessage(decisionsQuery.error)}
              </div>
            ) : !(decisionsQuery.data?.length) ? (
              <p className="muted" style={{ margin: 0 }}>
                No deterministic placement decisions recorded for this pool yet.
              </p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Time</th>
                      <th>Object</th>
                      <th>Chosen Provider</th>
                      <th>Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {decisionsQuery.data.map((d) => {
                      const prov = providerById.get(d.chosen_provider_id);
                      return (
                        <tr key={d.id}>
                          <td className="mono">{formatDate(d.created_at)}</td>
                          <td className="mono">{d.object_id ? d.object_id.slice(0, 12) : '—'}</td>
                          <td>{prov ? `${prov.name} (${prov.kind})` : d.chosen_provider_id}</td>
                          <td>{d.reason}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </>
  );
}
