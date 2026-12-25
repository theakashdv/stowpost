import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import uPlot from 'uplot';
import 'uplot/dist/uPlot.min.css';
import { apiFetch, formatBytes, SystemMetricsResp } from '../api';

export function ResourceMonitorApp() {
  const [intervalMs, setIntervalMs] = useState(5000);
  const [isVisible, setIsVisible] = useState(() => (typeof document !== 'undefined' ? !document.hidden : true));
  const [series, setSeries] = useState<{ ts: number[]; reqs: number[]; rssMb: number[] }>({
    ts: [],
    reqs: [],
    rssMb: [],
  });

  const chartHostRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onVis = () => setIsVisible(!document.hidden);
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
  }, []);

  const metrics = useQuery({
    queryKey: ['system-metrics'],
    queryFn: () => apiFetch<SystemMetricsResp>('/v1/system/metrics'),
    refetchInterval: isVisible ? intervalMs : Math.max(intervalMs, 30000),
  });

  useEffect(() => {
    if (!metrics.data) return;
    const nowSec = Math.floor(Date.now() / 1000);
    const reqTotal = metrics.data.application.http_requests_total;
    const rssMb = metrics.data.memory.process_rss_bytes
      ? Math.round(metrics.data.memory.process_rss_bytes / (1024 * 1024))
      : 0;
    setSeries((prev) => ({
      ts: [...prev.ts.slice(-59), nowSec],
      reqs: [...prev.reqs.slice(-59), reqTotal],
      rssMb: [...prev.rssMb.slice(-59), rssMb],
    }));
  }, [metrics.data?.timestamp]);

  useEffect(() => {
    const el = chartHostRef.current;
    if (!el || series.ts.length < 2) return;

    const plot = new uPlot(
      {
        width: Math.max(320, el.clientWidth - 8),
        height: 190,
        series: [
          {},
          { label: 'HTTP Requests', stroke: '#244CDB', width: 2 },
          { label: 'Process RSS (MiB)', stroke: '#15803D', width: 2 },
        ],
      },
      [series.ts, series.reqs, series.rssMb],
      el
    );
    return () => plot.destroy();
  }, [series]);

  const d = metrics.data;

  return (
    <div style={{ display: 'grid', gap: 10 }}>
      <div className="panel" style={{ marginBottom: 0, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <strong>System Resource Monitor</strong>
          <div className="muted" style={{ fontSize: 11 }}>
            {d ? `${d.platform} · Python ${d.python}` : 'Collecting telemetry...'}
          </div>
        </div>
        <select
          className="select"
          value={intervalMs}
          onChange={(e) => setIntervalMs(Number(e.target.value))}
          aria-label="Refresh interval"
        >
          <option value={2000}>Live (2s)</option>
          <option value={5000}>Normal (5s)</option>
          <option value={15000}>15s interval</option>
          <option value={60000}>1m interval</option>
        </select>
      </div>

      {d && (
        <>
          <div className="grid-metrics">
            <div className="panel">
              <div className="metric-label">CPU</div>
              <div className="metric-value tabular">{d.cpu.cpu_count ?? 'Unavailable'} cores</div>
              <div className="metric-sub tabular">
                User: {d.cpu.process_user_sec}s · Load 1m: {d.cpu.load_avg_1m ?? 'Unavailable'}
              </div>
            </div>
            <div className="panel">
              <div className="metric-label">Memory (Process / Host)</div>
              <div className="metric-value tabular">
                {d.memory.process_rss_bytes !== null ? formatBytes(d.memory.process_rss_bytes) : 'Unavailable'}
              </div>
              <div className="metric-sub tabular">
                Host Free: {d.memory.available_bytes !== null ? formatBytes(d.memory.available_bytes) : 'Unavailable'} /{' '}
                {d.memory.total_bytes !== null ? formatBytes(d.memory.total_bytes) : 'Unavailable'}
              </div>
            </div>
            <div className="panel">
              <div className="metric-label">Local Storage Disk</div>
              <div className="metric-value tabular">{formatBytes(d.local_disk.free_bytes)} free</div>
              <div className="metric-sub tabular">
                Used {formatBytes(d.local_disk.used_bytes)} of {formatBytes(d.local_disk.total_bytes)}
              </div>
            </div>
            <div className="panel">
              <div className="metric-label">Application Cache &amp; Transfers</div>
              <div className="metric-value tabular">
                {d.application.cache_hit_ratio !== null
                  ? `${Math.round(d.application.cache_hit_ratio * 100)}% hit`
                  : 'No hits yet'}
              </div>
              <div className="metric-sub tabular">
                HTTP Reqs: {d.application.http_requests_total} · Active TUS: {d.application.active_tus_uploads}
              </div>
            </div>
          </div>

          <div className="panel">
            <div className="metric-label" style={{ marginBottom: 6 }}>
              Real-Time Time Series (uPlot)
            </div>
            {series.ts.length < 2 ? (
              <div className="muted" style={{ fontSize: 12 }}>Waiting for second sample to plot live curve...</div>
            ) : (
              <div ref={chartHostRef} />
            )}
          </div>
        </>
      )}
    </div>
  );
}
