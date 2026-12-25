import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { apiFetch, WorkspaceEventRecord } from '../api';

export function useWorkspaceEvents(enabled: boolean) {
  const qc = useQueryClient();
  const [events, setEvents] = useState<WorkspaceEventRecord[]>([]);
  const [connected, setConnected] = useState(false);
  const lastIdRef = useRef(0);

  useEffect(() => {
    if (!enabled) {
      setEvents([]);
      setConnected(false);
      lastIdRef.current = 0;
      return;
    }

    let closed = false;
    let source: EventSource | null = null;
    let retryTimer: number | undefined;
    let backoffMs = 1000;

    const pushEvent = (evt: WorkspaceEventRecord) => {
      if (evt.id <= lastIdRef.current) return;
      lastIdRef.current = evt.id;
      setEvents((prev) => [evt, ...prev].slice(0, 150));

      if (evt.resource_type === 'object') {
        qc.invalidateQueries({ queryKey: ['objects'] });
        qc.invalidateQueries({ queryKey: ['usage'] });
        qc.invalidateQueries({ queryKey: ['tus-uploads'] });
      } else if (evt.resource_type === 'deployment' || evt.resource_type === 'site') {
        qc.invalidateQueries({ queryKey: ['sites'] });
        qc.invalidateQueries({ queryKey: ['deployments'] });
      } else if (evt.resource_type === 'job') {
        qc.invalidateQueries({ queryKey: ['jobs'] });
      } else if (evt.resource_type === 'backup') {
        qc.invalidateQueries({ queryKey: ['backups'] });
      } else if (evt.resource_type === 'workspace') {
        qc.invalidateQueries();
      } else if (evt.resource_type === 'tus') {
        qc.invalidateQueries({ queryKey: ['tus-uploads'] });
      }
    };

    const syncHistory = async () => {
      try {
        const hist = await apiFetch<{ items: WorkspaceEventRecord[] }>(
          `/v1/events/history?since_id=${lastIdRef.current}&limit=50`
        );
        for (const item of hist.items) pushEvent(item);
      } catch {
        // Ignore transient history polling errors cleanly
      }
    };

    const connect = () => {
      if (closed) return;
      const url = `/v1/events/stream?last_event_id=${lastIdRef.current}`;
      source = new EventSource(url, { withCredentials: true });

      source.addEventListener('connected', () => {
        setConnected(true);
        backoffMs = 1000;
        syncHistory();
      });

      const handleEvt = (msg: MessageEvent<string>) => {
        try {
          const parsed = JSON.parse(msg.data) as WorkspaceEventRecord;
          pushEvent(parsed);
        } catch {
          // ignore malformed SSE packet
        }
      };

      const eventNames = [
        'object.uploaded',
        'object.deleted',
        'object.renamed',
        'object.updated',
        'object.version_restored',
        'tus.progress',
        'tus.completed',
        'site.deployed',
        'job.cancelled',
        'job.requeued',
        'backup.completed',
        'bucket.created',
        'workspace.switched',
      ];
      for (const name of eventNames) {
        source.addEventListener(name, handleEvt as EventListener);
      }
      source.onmessage = handleEvt;

      source.onerror = () => {
        setConnected(false);
        source?.close();
        source = null;
        if (!closed) {
          syncHistory();
          const wait = backoffMs;
          backoffMs = Math.min(30000, backoffMs * 2);
          retryTimer = window.setTimeout(connect, wait);
        }
      };
    };

    syncHistory();
    connect();

    return () => {
      closed = true;
      if (retryTimer) window.clearTimeout(retryTimer);
      source?.close();
    };
  }, [enabled, qc]);

  return { events, connected, clearEvents: () => setEvents([]) };
}
