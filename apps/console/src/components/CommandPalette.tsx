import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight,
  Command,
  FileSearch,
  RefreshCw,
  Search,
  SunMoon,
  X,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { apiFetch, asArray, formatBytes, SectionId, StorageObject } from '../api';

export interface PaletteNavItem {
  id: SectionId;
  label: string;
  keywords: string;
}

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  navItems: PaletteNavItem[];
  onNavigate: (section: SectionId) => void;
  onInspectObject: (obj: StorageObject) => void;
  onOpenSearchInDam: (query: string) => void;
  onToggleTheme: () => void;
  onRefreshAll: () => void;
  onReconcileQuota: () => void;
  onExportPortability: () => void;
}

interface PaletteEntry {
  key: string;
  group: 'Navigation' | 'Actions' | 'Object Search';
  title: string;
  subtitle?: string;
  badge?: string;
  onRun: () => void;
}

const OPERATORS = ['mime:image/*', 'class:WARM', 'tag:', 'ext:pdf', 'size:>1048576', 'sha:'];

export function CommandPalette({
  open,
  onClose,
  navItems,
  onNavigate,
  onInspectObject,
  onOpenSearchInDam,
  onToggleTheme,
  onRefreshAll,
  onReconcileQuota,
  onExportPortability,
}: CommandPaletteProps) {
  const [query, setQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) {
      setQuery('');
      setDebouncedQuery('');
      setActiveIndex(0);
      return;
    }
    const timer = window.setTimeout(() => {
      inputRef.current?.focus();
    }, 10);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedQuery(query.trim()), 200);
    return () => window.clearTimeout(t);
  }, [query]);

  const searchQuery = useQuery({
    queryKey: ['palette-search', debouncedQuery],
    queryFn: async () => {
      try {
        return await apiFetch<StorageObject[] | { items: StorageObject[] }>(
          `/v1/search?q=${encodeURIComponent(debouncedQuery)}&limit=8`
        );
      } catch (err) {
        // Fallback to /v1/objects?q=... if /v1/search is unavailable on older nodes
        if (err instanceof Error && err.message.startsWith('404')) {
          return apiFetch<{ items: StorageObject[] }>(
            `/v1/objects?q=${encodeURIComponent(debouncedQuery)}&limit=8`
          );
        }
        throw err;
      }
    },
    enabled: open && debouncedQuery.length >= 2,
    retry: false,
  });

  const entries = useMemo<PaletteEntry[]>(() => {
    const q = query.trim().toLowerCase();
    const list: PaletteEntry[] = [];

    const objects = asArray(searchQuery.data);
    if (debouncedQuery.length >= 2) {
      for (const obj of objects) {
        list.push({
          key: `obj:${obj.id}`,
          group: 'Object Search',
          title: obj.object_key,
          subtitle: `${obj.mime_type} · ${formatBytes(obj.size_bytes)} · ${obj.id.slice(0, 8)}`,
          badge: obj.storage_class,
          onRun: () => {
            onInspectObject(obj);
            onClose();
          },
        });
      }
      list.push({
        key: `dam-search:${debouncedQuery}`,
        group: 'Object Search',
        title: `Search "${debouncedQuery}" in DAM & Search`,
        subtitle: 'Open full operator search results',
        badge: 'Search',
        onRun: () => {
          onOpenSearchInDam(debouncedQuery);
          onClose();
        },
      });
    }

    for (const nav of navItems) {
      if (!q || nav.label.toLowerCase().includes(q) || nav.keywords.toLowerCase().includes(q)) {
        list.push({
          key: `nav:${nav.id}`,
          group: 'Navigation',
          title: nav.label,
          subtitle: `Go to ${nav.label}`,
          badge: 'View',
          onRun: () => {
            onNavigate(nav.id);
            onClose();
          },
        });
      }
    }

    const actions: PaletteEntry[] = [
      {
        key: 'act:theme',
        group: 'Actions',
        title: 'Toggle Dark / Light Theme',
        subtitle: 'Switch console color scheme',
        badge: 'Action',
        onRun: () => {
          onToggleTheme();
          onClose();
        },
      },
      {
        key: 'act:refresh',
        group: 'Actions',
        title: 'Refresh All Queries',
        subtitle: 'Re-fetch node, storage, and job state',
        badge: 'Action',
        onRun: () => {
          onRefreshAll();
          onClose();
        },
      },
      {
        key: 'act:reconcile',
        group: 'Actions',
        title: 'Reconcile Workspace Quota',
        subtitle: 'POST /v1/workspaces/reconcile-quota',
        badge: 'Diagnostics',
        onRun: () => {
          onReconcileQuota();
          onClose();
        },
      },
      {
        key: 'act:export',
        group: 'Actions',
        title: 'Export Portability Archive',
        subtitle: 'Download workspace portability bundle',
        badge: 'Diagnostics',
        onRun: () => {
          onExportPortability();
          onClose();
        },
      },
    ];

    for (const act of actions) {
      if (!q || act.title.toLowerCase().includes(q) || (act.subtitle || '').toLowerCase().includes(q)) {
        list.push(act);
      }
    }

    return list;
  }, [
    query,
    debouncedQuery,
    searchQuery.data,
    navItems,
    onNavigate,
    onInspectObject,
    onOpenSearchInDam,
    onToggleTheme,
    onRefreshAll,
    onReconcileQuota,
    onExportPortability,
    onClose,
  ]);

  useEffect(() => {
    setActiveIndex(0);
  }, [entries.length, query]);

  if (!open) return null;

  const grouped = new Map<string, Array<PaletteEntry & { flatIndex: number }>>();
  entries.forEach((entry, idx) => {
    const arr = grouped.get(entry.group) || [];
    arr.push({ ...entry, flatIndex: idx });
    grouped.set(entry.group, arr);
  });

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="command-modal"
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault();
            onClose();
          } else if (e.key === 'ArrowDown') {
            e.preventDefault();
            setActiveIndex((i) => (entries.length ? (i + 1) % entries.length : 0));
          } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            setActiveIndex((i) => (entries.length ? (i - 1 + entries.length) % entries.length : 0));
          } else if (e.key === 'Enter' && entries[activeIndex]) {
            e.preventDefault();
            entries[activeIndex].onRun();
          }
        }}
      >
        <div className="command-input-wrap">
          <Search size={16} aria-hidden="true" className="muted" />
          <input
            ref={inputRef}
            className="command-input"
            aria-label="Search commands or objects using operators"
            placeholder="Jump to view, run action, or search (mime:, class:, tag:, ext:, size:, sha:)..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button type="button" className="btn btn-sm" onClick={onClose} aria-label="Close command palette">
            <X size={14} /> Esc
          </button>
        </div>

        <div
          style={{
            display: 'flex',
            gap: 6,
            flexWrap: 'wrap',
            padding: '8px 14px',
            borderBottom: '1px solid var(--border)',
            background: 'var(--bg-subtle)',
          }}
        >
          <span className="muted" style={{ fontSize: 11, display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <Command size={12} /> Operators:
          </span>
          {OPERATORS.map((op) => (
            <button
              key={op}
              type="button"
              className="chip-btn mono"
              onClick={() => {
                setQuery((prev) => (prev ? `${prev.trim()} ${op}` : op));
                inputRef.current?.focus();
              }}
            >
              {op}
            </button>
          ))}
        </div>

        <div className="command-list" role="listbox" aria-label="Command palette results">
          {searchQuery.isFetching && debouncedQuery.length >= 2 && (
            <div className="muted" style={{ padding: '6px 10px', fontSize: 12 }}>
              Searching objects...
            </div>
          )}
          {searchQuery.isError && debouncedQuery.length >= 2 && (
            <div style={{ padding: '6px 10px', fontSize: 12, color: 'var(--danger)' }}>
              Search error: {searchQuery.error instanceof Error ? searchQuery.error.message : 'Failed'}
            </div>
          )}

          {entries.length === 0 ? (
            <div className="muted" style={{ padding: 16 }}>
              No matching views, actions, or objects.
            </div>
          ) : (
            Array.from(grouped.entries()).map(([group, items]) => (
              <div key={group}>
                <div className="command-section-title">{group}</div>
                {items.map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    role="option"
                    aria-selected={activeIndex === item.flatIndex}
                    data-active={activeIndex === item.flatIndex}
                    className="command-item"
                    onMouseEnter={() => setActiveIndex(item.flatIndex)}
                    onClick={item.onRun}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                      {item.group === 'Object Search' ? (
                        <FileSearch size={15} className="muted" />
                      ) : item.group === 'Actions' ? (
                        item.key === 'act:theme' ? <SunMoon size={15} className="muted" /> : <RefreshCw size={15} className="muted" />
                      ) : (
                        <ArrowRight size={15} className="muted" />
                      )}
                      <div style={{ minWidth: 0 }}>
                        <div style={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {item.title}
                        </div>
                        {item.subtitle && (
                          <div className="muted" style={{ fontSize: 11, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {item.subtitle}
                          </div>
                        )}
                      </div>
                    </div>
                    {item.badge && <span className="badge">{item.badge}</span>}
                  </button>
                ))}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
