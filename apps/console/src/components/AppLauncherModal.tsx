import { Search, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ConsoleAppId } from '../api';
import { CONSOLE_APP_REGISTRY, LauncherCategory } from '../registry/appRegistry';

const CATEGORY_ORDER: LauncherCategory[] = [
  'STORAGE',
  'HOSTING',
  'MEDIA',
  'DEVELOPMENT',
  'SYSTEM',
  'ADMINISTRATION',
];

interface AppLauncherModalProps {
  open: boolean;
  onClose: () => void;
  onLaunch: (appId: ConsoleAppId, newInstance?: boolean) => void;
}

export function AppLauncherModal({ open, onClose, onLaunch }: AppLauncherModalProps) {
  const [query, setQuery] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) {
      setQuery('');
      return;
    }
    const timer = window.setTimeout(() => inputRef.current?.focus(), 10);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return CONSOLE_APP_REGISTRY.filter(
      (app) =>
        !q ||
        app.title.toLowerCase().includes(q) ||
        app.category.toLowerCase().includes(q) ||
        app.description.toLowerCase().includes(q) ||
        app.keywords.toLowerCase().includes(q)
    );
  }, [query]);

  if (!open) return null;

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="STOWPOST Application Launcher"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-card" style={{ width: 'min(920px, 95vw)' }}>
        <div className="topbar" style={{ marginBottom: 10 }}>
          <div>
            <strong>Application Launcher</strong>
            <div className="muted" style={{ fontSize: 11 }}>
              Launch real STOWPOST infrastructure tools in Workspace tabs or Desktop windows
            </div>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClose} aria-label="Close launcher">
            <X size={13} />
          </button>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
          <Search size={15} className="muted" />
          <input
            ref={inputRef}
            className="input"
            style={{ flex: 1 }}
            placeholder="Filter applications by name, responsibility, or keyword..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Filter applications"
          />
        </div>

        <div style={{ display: 'grid', gap: 14 }}>
          {CATEGORY_ORDER.map((cat) => {
            const apps = filtered.filter((a) => a.category === cat);
            if (!apps.length) return null;
            return (
              <section key={cat}>
                <div className="nav-group-label" style={{ paddingLeft: 0, marginBottom: 6 }}>
                  {cat}
                </div>
                <div className="launcher-grid">
                  {apps.map((app) => (
                    <div key={app.id} className="launcher-card">
                      <button
                        type="button"
                        style={{
                          border: 'none',
                          background: 'transparent',
                          padding: 0,
                          textAlign: 'left',
                          cursor: 'pointer',
                        }}
                        onClick={() => {
                          onLaunch(app.id, false);
                          onClose();
                        }}
                      >
                        <div style={{ fontWeight: 700, fontSize: 12 }}>{app.title}</div>
                        <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                          {app.description}
                        </div>
                      </button>
                      {app.allowMultiple && (
                        <div style={{ marginTop: 4 }}>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => {
                              onLaunch(app.id, true);
                              onClose();
                            }}
                          >
                            + New Window
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </section>
            );
          })}
          {filtered.length === 0 && (
            <p className="muted" style={{ margin: 0 }}>
              No applications matched "{query}".
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
