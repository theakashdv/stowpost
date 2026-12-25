import {
  Maximize2,
  Minimize2,
  Pin,
  PinOff,
  Square,
  X,
} from 'lucide-react';
import { ReactNode } from 'react';
import { Rnd } from 'react-rnd';
import { ConsoleAppId } from '../api';
import { useWorkspaceStore, WindowInstance } from '../store/workspaceStore';

interface WindowManagerCanvasProps {
  renderApp: (win: WindowInstance) => ReactNode;
}

const DESKTOP_SHORTCUTS: Array<{ appId: ConsoleAppId; label: string }> = [
  { appId: 'explorer', label: 'STOWPOST Explorer' },
  { appId: 'terminal', label: 'Terminal' },
  { appId: 'code-editor', label: 'Code Editor' },
  { appId: 'sites-manager', label: 'Sites & Domains' },
  { appId: 'media-player', label: 'Media Player' },
  { appId: 'resource-monitor', label: 'Resource Monitor' },
  { appId: 'providers', label: 'Providers' },
  { appId: 'backups-recovery', label: 'Backups' },
];

export function WindowManagerCanvas({ renderApp }: WindowManagerCanvasProps) {
  const {
    windows,
    activeWindowId,
    openApp,
    closeWindow,
    minimizeWindow,
    maximizeWindow,
    focusWindow,
    pinWindow,
    moveWindow,
    resizeWindow,
    snapWindow,
    arrangeWindows,
    resetLayout,
  } = useWorkspaceStore();

  const sortedWindows = [...windows].sort((a, b) => a.zIndex - b.zIndex);

  return (
    <div className="desktop-stage">
      <div className="desktop-canvas" aria-label="STOWPOST Desktop Environment">
        <div className="desktop-shortcuts">
          {DESKTOP_SHORTCUTS.map((sc) => (
            <button
              key={sc.appId}
              type="button"
              className="desktop-shortcut-btn"
              onClick={() => openApp(sc.appId, { newInstance: sc.appId === 'explorer' })}
            >
              <span className="badge badge-cobalt">{sc.label.slice(0, 2).toUpperCase()}</span>
              <span>{sc.label}</span>
            </button>
          ))}
        </div>

        {sortedWindows
          .filter((w) => !w.minimized)
          .map((win) => {
            const isActive = win.id === activeWindowId;
            const zIndex = win.pinned ? 1200 + win.zIndex : 10 + win.zIndex;

            if (win.maximized) {
              return (
                <section
                  key={win.id}
                  className={`os-window ${isActive ? 'os-window-active' : ''}`}
                  style={{
                    position: 'absolute',
                    inset: 6,
                    width: 'calc(100% - 12px)',
                    height: 'calc(100% - 12px)',
                    zIndex,
                  }}
                  aria-label={win.title}
                  onMouseDown={() => focusWindow(win.id)}
                >
                  <WindowTitleBar
                    win={win}
                    onFocus={() => focusWindow(win.id)}
                    onPin={() => pinWindow(win.id)}
                    onSnap={(z) => snapWindow(win.id, z)}
                    onMin={() => minimizeWindow(win.id)}
                    onMax={() => maximizeWindow(win.id)}
                    onClose={() => closeWindow(win.id)}
                  />
                  <div className="os-window-body">{renderApp(win)}</div>
                </section>
              );
            }

            return (
              <Rnd
                key={win.id}
                size={{ width: win.width, height: win.height }}
                position={{ x: win.x, y: win.y }}
                minWidth={360}
                minHeight={260}
                bounds="parent"
                dragHandleClassName="os-titlebar"
                style={{ zIndex }}
                onMouseDown={() => focusWindow(win.id)}
                onDragStop={(_e, d) => moveWindow(win.id, d.x, d.y)}
                onResizeStop={(_e, _dir, ref, _delta, pos) =>
                  resizeWindow(
                    win.id,
                    parseInt(ref.style.width, 10),
                    parseInt(ref.style.height, 10),
                    pos.x,
                    pos.y
                  )
                }
              >
                <section
                  className={`os-window ${isActive ? 'os-window-active' : ''}`}
                  aria-label={win.title}
                >
                  <WindowTitleBar
                    win={win}
                    onFocus={() => focusWindow(win.id)}
                    onPin={() => pinWindow(win.id)}
                    onSnap={(z) => snapWindow(win.id, z)}
                    onMin={() => minimizeWindow(win.id)}
                    onMax={() => maximizeWindow(win.id)}
                    onClose={() => closeWindow(win.id)}
                  />
                  <div className="os-window-body">{renderApp(win)}</div>
                </section>
              </Rnd>
            );
          })}
      </div>

      <div className="desktop-taskbar" aria-label="Window taskbar">
        <div className="taskbar-items">
          {windows.map((w) => (
            <button
              key={w.id}
              type="button"
              className={`taskbar-btn ${w.id === activeWindowId && !w.minimized ? 'taskbar-btn-active' : ''}`}
              onClick={() => (w.id === activeWindowId && !w.minimized ? minimizeWindow(w.id) : focusWindow(w.id))}
            >
              <span>{w.title}</span>
              {w.minimized && <span className="muted">(min)</span>}
            </button>
          ))}
        </div>
        <div className="row-actions">
          <button type="button" className="btn btn-sm" onClick={() => arrangeWindows('tile')}>
            Tile
          </button>
          <button type="button" className="btn btn-sm" onClick={() => arrangeWindows('cascade')}>
            Cascade
          </button>
          <button type="button" className="btn btn-sm" onClick={resetLayout}>
            Reset
          </button>
        </div>
      </div>
    </div>
  );
}

function WindowTitleBar({
  win,
  onFocus,
  onPin,
  onSnap,
  onMin,
  onMax,
  onClose,
}: {
  win: WindowInstance;
  onFocus: () => void;
  onPin: () => void;
  onSnap: (zone: 'left' | 'right' | 'top' | 'bottom') => void;
  onMin: () => void;
  onMax: () => void;
  onClose: () => void;
}) {
  return (
    <div className="os-titlebar" onDoubleClick={onMax} onMouseDown={onFocus}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
        <strong style={{ fontSize: 12, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {win.title}
        </strong>
        {win.pinned && <span className="badge badge-cobalt">Pinned</span>}
      </div>
      <div className="row-actions" onMouseDown={(e) => e.stopPropagation()}>
        <button type="button" className="btn btn-sm" title="Snap Left" onClick={() => onSnap('left')}>
          L
        </button>
        <button type="button" className="btn btn-sm" title="Snap Right" onClick={() => onSnap('right')}>
          R
        </button>
        <button
          type="button"
          className="btn btn-sm"
          title={win.pinned ? 'Unpin' : 'Pin above windows'}
          onClick={onPin}
          aria-label="Pin window"
        >
          {win.pinned ? <PinOff size={11} /> : <Pin size={11} />}
        </button>
        <button type="button" className="btn btn-sm" onClick={onMin} aria-label="Minimize window">
          <Minimize2 size={11} />
        </button>
        <button type="button" className="btn btn-sm" onClick={onMax} aria-label="Maximize or restore window">
          {win.maximized ? <Square size={11} /> : <Maximize2 size={11} />}
        </button>
        <button type="button" className="btn btn-sm btn-danger" onClick={onClose} aria-label="Close window">
          <X size={11} />
        </button>
      </div>
    </div>
  );
}
