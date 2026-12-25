import { create } from 'zustand';
import type { ConsoleAppId, OperatingMode } from '../api';
import { APP_BY_ID } from '../registry/appRegistry';

export interface WindowInstance {
  id: string;
  appId: ConsoleAppId;
  title: string;
  x: number;
  y: number;
  width: number;
  height: number;
  zIndex: number;
  minimized: boolean;
  maximized: boolean;
  pinned: boolean;
  tabGroupId: string;
  props: Record<string, unknown>;
}

export type ShortcutActionId =
  | 'commandPalette'
  | 'toggleExplorer'
  | 'globalSearch'
  | 'saveEditor'
  | 'dismissOverlay';

export type ShortcutMap = Record<ShortcutActionId, string>;

export const DEFAULT_SHORTCUTS: ShortcutMap = {
  commandPalette: 'mod+k',
  toggleExplorer: 'mod+b',
  globalSearch: 'mod+shift+f',
  saveEditor: 'mod+s',
  dismissOverlay: 'escape',
};

interface WorkspaceState {
  mode: OperatingMode;
  theme: 'light' | 'dark';
  density: 'compact' | 'comfortable';
  sidebarCollapsed: boolean;
  bottomPanelOpen: boolean;
  bottomPanelTab: 'terminal' | 'events' | 'transfers';
  inspectorOpen: boolean;
  inspectedObjectId: string | null;
  activeAppId: ConsoleAppId;
  activeWindowId: string | null;
  windows: WindowInstance[];
  nextZ: number;
  shortcuts: ShortcutMap;
  selectedObjectIds: string[];
  explorerBucketByWin: Record<string, string>;
  explorerHistoryByWin: Record<string, { stack: string[]; idx: number }>;
  clipboard: { mode: 'copy' | 'cut'; objectIds: string[]; bucketId: string } | null;

  setMode: (mode: OperatingMode) => void;
  setTheme: (theme: 'light' | 'dark') => void;
  setDensity: (density: 'compact' | 'comfortable') => void;
  toggleSidebar: () => void;
  setBottomPanel: (open: boolean, tab?: 'terminal' | 'events' | 'transfers') => void;
  setInspectorOpen: (open: boolean) => void;
  setInspectedObjectId: (objectId: string | null) => void;
  setActiveAppId: (appId: ConsoleAppId) => void;
  setShortcut: (action: ShortcutActionId, combo: string) => void;

  openApp: (
    appId: ConsoleAppId,
    opts?: { title?: string; props?: Record<string, unknown>; newInstance?: boolean }
  ) => string;
  closeWindow: (winId: string) => void;
  minimizeWindow: (winId: string) => void;
  maximizeWindow: (winId: string) => void;
  restoreWindow: (winId: string) => void;
  focusWindow: (winId: string) => void;
  pinWindow: (winId: string) => void;
  moveWindow: (winId: string, x: number, y: number) => void;
  resizeWindow: (winId: string, width: number, height: number, x?: number, y?: number) => void;
  snapWindow: (winId: string, zone: 'left' | 'right' | 'top' | 'bottom' | 'tl' | 'tr' | 'bl' | 'br') => void;
  groupWindowWith: (sourceWinId: string, targetGroupId: string) => void;
  detachWindowTab: (winId: string) => void;
  arrangeWindows: (layout: 'tile' | 'cascade') => void;
  resetLayout: () => void;

  setSelectedObjectIds: (ids: string[]) => void;
  setExplorerBucket: (winId: string, bucketId: string) => void;
  explorerBack: (winId: string) => void;
  explorerForward: (winId: string) => void;
  setClipboard: (clip: { mode: 'copy' | 'cut'; objectIds: string[]; bucketId: string } | null) => void;

  exportSerializableState: () => Record<string, unknown>;
  hydratePreferences: (prefs: {
    mode?: OperatingMode;
    theme?: 'light' | 'dark';
    density?: 'compact' | 'comfortable';
    state?: Record<string, unknown>;
  }) => void;
  resetForAccountSwitch: () => void;
}

function clampWindowBounds(x: number, y: number, w: number, h: number) {
  const vw = typeof window !== 'undefined' ? window.innerWidth : 1440;
  const vh = typeof window !== 'undefined' ? window.innerHeight : 900;
  const width = Math.max(360, Math.min(w, Math.max(360, vw - 24)));
  const height = Math.max(260, Math.min(h, Math.max(260, vh - 96)));
  const maxX = Math.max(8, vw - 140);
  const maxY = Math.max(8, vh - 120);
  return {
    x: Math.max(8, Math.min(x, maxX)),
    y: Math.max(8, Math.min(y, maxY)),
    width,
    height,
  };
}

function makeDefaultWindows(): WindowInstance[] {
  return [
    {
      id: 'win-explorer-1',
      appId: 'explorer',
      title: 'STOWPOST Explorer',
      x: 24,
      y: 20,
      width: 860,
      height: 540,
      zIndex: 10,
      minimized: false,
      maximized: false,
      pinned: false,
      tabGroupId: 'grp-main',
      props: {},
    },
  ];
}

export const useWorkspaceStore = create<WorkspaceState>((set, get) => ({
  mode: 'workspace',
  theme: 'light',
  density: 'compact',
  sidebarCollapsed: false,
  bottomPanelOpen: false,
  bottomPanelTab: 'terminal',
  inspectorOpen: true,
  inspectedObjectId: null,
  activeAppId: 'explorer',
  activeWindowId: 'win-explorer-1',
  windows: makeDefaultWindows(),
  nextZ: 12,
  shortcuts: { ...DEFAULT_SHORTCUTS },
  selectedObjectIds: [],
  explorerBucketByWin: {},
  explorerHistoryByWin: {},
  clipboard: null,

  setMode: (mode) => set({ mode }),
  setTheme: (theme) => {
    if (typeof document !== 'undefined') {
      document.documentElement.setAttribute('data-theme', theme);
    }
    set({ theme });
  },
  setDensity: (density) => set({ density }),
  toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
  setBottomPanel: (open, tab) =>
    set((s) => ({ bottomPanelOpen: open, bottomPanelTab: tab ?? s.bottomPanelTab })),
  setInspectorOpen: (open) => set({ inspectorOpen: open }),
  setInspectedObjectId: (objectId) =>
    set({ inspectedObjectId: objectId, ...(objectId ? { inspectorOpen: true } : {}) }),
  setActiveAppId: (appId) => set({ activeAppId: appId }),
  setShortcut: (action, combo) =>
    set((s) => ({ shortcuts: { ...s.shortcuts, [action]: combo.toLowerCase() } })),

  openApp: (appId, opts) => {
    const state = get();
    const spec = APP_BY_ID[appId];
    const allowMulti = spec?.allowMultiple ?? true;

    if (!opts?.newInstance && !allowMulti) {
      const existing = state.windows.find((w) => w.appId === appId);
      if (existing) {
        set((s) => ({
          activeAppId: appId,
          activeWindowId: existing.id,
          nextZ: s.nextZ + 1,
          windows: s.windows.map((w) =>
            w.id === existing.id
              ? {
                  ...w,
                  minimized: false,
                  zIndex: s.nextZ,
                  props: opts?.props ? { ...w.props, ...opts.props } : w.props,
                }
              : w
          ),
        }));
        return existing.id;
      }
    }

    const idx = state.windows.length;
    const defW = spec?.defaultSize.width ?? 820;
    const defH = spec?.defaultSize.height ?? 540;
    const bounds = clampWindowBounds(36 + (idx % 6) * 28, 24 + (idx % 6) * 26, defW, defH);
    const id = `win-${appId}-${Date.now().toString(36)}-${Math.floor(Math.random() * 999)}`;
    const newWin: WindowInstance = {
      id,
      appId,
      title: opts?.title || spec?.title || appId,
      ...bounds,
      zIndex: state.nextZ,
      minimized: false,
      maximized: false,
      pinned: false,
      tabGroupId: `grp-${id}`,
      props: opts?.props || {},
    };
    set((s) => ({
      activeAppId: appId,
      activeWindowId: id,
      nextZ: s.nextZ + 1,
      windows: [...s.windows, newWin],
    }));
    return id;
  },

  closeWindow: (winId) =>
    set((s) => {
      const remaining = s.windows.filter((w) => w.id !== winId);
      const nextActive = remaining.length
        ? [...remaining].sort((a, b) => b.zIndex - a.zIndex)[0]
        : null;
      return {
        windows: remaining,
        activeWindowId: s.activeWindowId === winId ? (nextActive?.id ?? null) : s.activeWindowId,
        ...(nextActive && s.activeWindowId === winId ? { activeAppId: nextActive.appId } : {}),
      };
    }),

  minimizeWindow: (winId) =>
    set((s) => ({
      windows: s.windows.map((w) => (w.id === winId ? { ...w, minimized: true } : w)),
    })),

  maximizeWindow: (winId) =>
    set((s) => ({
      nextZ: s.nextZ + 1,
      activeWindowId: winId,
      windows: s.windows.map((w) =>
        w.id === winId ? { ...w, maximized: !w.maximized, minimized: false, zIndex: s.nextZ } : w
      ),
    })),

  restoreWindow: (winId) =>
    set((s) => ({
      nextZ: s.nextZ + 1,
      activeWindowId: winId,
      windows: s.windows.map((w) =>
        w.id === winId ? { ...w, minimized: false, maximized: false, zIndex: s.nextZ } : w
      ),
    })),

  focusWindow: (winId) =>
    set((s) => {
      const target = s.windows.find((w) => w.id === winId);
      if (!target) return s;
      return {
        activeWindowId: winId,
        activeAppId: target.appId,
        nextZ: s.nextZ + 1,
        windows: s.windows.map((w) =>
          w.id === winId ? { ...w, minimized: false, zIndex: s.nextZ } : w
        ),
      };
    }),

  pinWindow: (winId) =>
    set((s) => ({
      windows: s.windows.map((w) => (w.id === winId ? { ...w, pinned: !w.pinned } : w)),
    })),

  moveWindow: (winId, x, y) =>
    set((s) => ({
      windows: s.windows.map((w) => {
        if (w.id !== winId) return w;
        const clamped = clampWindowBounds(x, y, w.width, w.height);
        return { ...w, x: clamped.x, y: clamped.y };
      }),
    })),

  resizeWindow: (winId, width, height, x, y) =>
    set((s) => ({
      windows: s.windows.map((w) => {
        if (w.id !== winId) return w;
        const clamped = clampWindowBounds(x ?? w.x, y ?? w.y, width, height);
        return { ...w, ...clamped };
      }),
    })),

  snapWindow: (winId, zone) =>
    set((s) => {
      const vw = typeof window !== 'undefined' ? Math.max(760, window.innerWidth - 64) : 1280;
      const vh = typeof window !== 'undefined' ? Math.max(460, window.innerHeight - 108) : 760;
      const halfW = Math.floor(vw / 2) - 8;
      const halfH = Math.floor(vh / 2) - 8;
      const rectMap: Record<typeof zone, { x: number; y: number; width: number; height: number }> = {
        left: { x: 8, y: 8, width: halfW, height: vh - 12 },
        right: { x: halfW + 16, y: 8, width: halfW, height: vh - 12 },
        top: { x: 8, y: 8, width: vw - 12, height: halfH },
        bottom: { x: 8, y: halfH + 16, width: vw - 12, height: halfH },
        tl: { x: 8, y: 8, width: halfW, height: halfH },
        tr: { x: halfW + 16, y: 8, width: halfW, height: halfH },
        bl: { x: 8, y: halfH + 16, width: halfW, height: halfH },
        br: { x: halfW + 16, y: halfH + 16, width: halfW, height: halfH },
      };
      return {
        nextZ: s.nextZ + 1,
        activeWindowId: winId,
        windows: s.windows.map((w) =>
          w.id === winId
            ? { ...w, ...rectMap[zone], maximized: false, minimized: false, zIndex: s.nextZ }
            : w
        ),
      };
    }),

  groupWindowWith: (sourceWinId, targetGroupId) =>
    set((s) => ({
      windows: s.windows.map((w) =>
        w.id === sourceWinId ? { ...w, tabGroupId: targetGroupId, minimized: false } : w
      ),
    })),

  detachWindowTab: (winId) =>
    set((s) => ({
      windows: s.windows.map((w, idx) =>
        w.id === winId
          ? { ...w, tabGroupId: `grp-${winId}-${Date.now()}`, x: w.x + 24 + idx * 4, y: w.y + 24 }
          : w
      ),
    })),

  arrangeWindows: (layout) =>
    set((s) => {
      const visible = s.windows.filter((w) => !w.minimized);
      if (visible.length === 0) return s;
      const vw = typeof window !== 'undefined' ? Math.max(760, window.innerWidth - 64) : 1280;
      const vh = typeof window !== 'undefined' ? Math.max(460, window.innerHeight - 108) : 760;

      if (layout === 'cascade') {
        const mapped = s.windows.map((w, idx) =>
          w.minimized
            ? w
            : {
                ...w,
                maximized: false,
                x: 24 + (idx % 6) * 32,
                y: 18 + (idx % 6) * 28,
                width: Math.min(820, vw - 140),
                height: Math.min(540, vh - 100),
              }
        );
        return { windows: mapped };
      }

      const cols = visible.length <= 1 ? 1 : visible.length <= 4 ? 2 : 3;
      const rows = Math.ceil(visible.length / cols);
      const cellW = Math.floor((vw - 16) / cols);
      const cellH = Math.floor((vh - 16) / rows);
      const visIds = new Map(visible.map((w, i) => [w.id, i]));
      const tiled = s.windows.map((w) => {
        const pos = visIds.get(w.id);
        if (pos === undefined) return w;
        const c = pos % cols;
        const r = Math.floor(pos / cols);
        return {
          ...w,
          maximized: false,
          x: 8 + c * cellW,
          y: 8 + r * cellH,
          width: Math.max(360, cellW - 8),
          height: Math.max(260, cellH - 8),
        };
      });
      return { windows: tiled };
    }),

  resetLayout: () =>
    set({
      mode: 'workspace',
      sidebarCollapsed: false,
      bottomPanelOpen: false,
      inspectorOpen: true,
      activeAppId: 'explorer',
      windows: makeDefaultWindows(),
      activeWindowId: 'win-explorer-1',
    }),

  setSelectedObjectIds: (ids) => set({ selectedObjectIds: ids }),

  setExplorerBucket: (winId, bucketId) =>
    set((s) => {
      const prev = s.explorerHistoryByWin[winId] ?? { stack: [], idx: -1 };
      const sliced = prev.stack.slice(0, prev.idx + 1);
      const nextStack = [...sliced, bucketId];
      return {
        explorerBucketByWin: { ...s.explorerBucketByWin, [winId]: bucketId },
        explorerHistoryByWin: {
          ...s.explorerHistoryByWin,
          [winId]: { stack: nextStack, idx: nextStack.length - 1 },
        },
      };
    }),

  explorerBack: (winId) =>
    set((s) => {
      const h = s.explorerHistoryByWin[winId];
      if (!h || h.idx <= 0) return s;
      const nextIdx = h.idx - 1;
      return {
        explorerBucketByWin: { ...s.explorerBucketByWin, [winId]: h.stack[nextIdx] },
        explorerHistoryByWin: { ...s.explorerHistoryByWin, [winId]: { ...h, idx: nextIdx } },
      };
    }),

  explorerForward: (winId) =>
    set((s) => {
      const h = s.explorerHistoryByWin[winId];
      if (!h || h.idx >= h.stack.length - 1) return s;
      const nextIdx = h.idx + 1;
      return {
        explorerBucketByWin: { ...s.explorerBucketByWin, [winId]: h.stack[nextIdx] },
        explorerHistoryByWin: { ...s.explorerHistoryByWin, [winId]: { ...h, idx: nextIdx } },
      };
    }),

  setClipboard: (clip) => set({ clipboard: clip }),

  exportSerializableState: () => {
    const s = get();
    return {
      sidebarCollapsed: s.sidebarCollapsed,
      bottomPanelOpen: s.bottomPanelOpen,
      bottomPanelTab: s.bottomPanelTab,
      inspectorOpen: s.inspectorOpen,
      activeAppId: s.activeAppId,
      activeWindowId: s.activeWindowId,
      windows: s.windows.map((w) => ({
        id: w.id,
        appId: w.appId,
        title: w.title,
        x: w.x,
        y: w.y,
        width: w.width,
        height: w.height,
        zIndex: w.zIndex,
        minimized: w.minimized,
        maximized: w.maximized,
        pinned: w.pinned,
        tabGroupId: w.tabGroupId,
        props: w.props,
      })),
      shortcuts: s.shortcuts,
      explorerBucketByWin: s.explorerBucketByWin,
    };
  },

  hydratePreferences: (prefs) => {
    const st = (prefs.state ?? {}) as Record<string, unknown>;
    const rawWindows = Array.isArray(st.windows) ? (st.windows as WindowInstance[]) : null;
    const theme = prefs.theme === 'dark' ? 'dark' : 'light';
    if (typeof document !== 'undefined') {
      document.documentElement.setAttribute('data-theme', theme);
    }
    set((s) => ({
      mode: prefs.mode ?? s.mode,
      theme,
      density: prefs.density ?? s.density,
      sidebarCollapsed: typeof st.sidebarCollapsed === 'boolean' ? st.sidebarCollapsed : s.sidebarCollapsed,
      bottomPanelOpen: typeof st.bottomPanelOpen === 'boolean' ? st.bottomPanelOpen : s.bottomPanelOpen,
      bottomPanelTab:
        st.bottomPanelTab === 'terminal' || st.bottomPanelTab === 'events' || st.bottomPanelTab === 'transfers'
          ? st.bottomPanelTab
          : s.bottomPanelTab,
      inspectorOpen: typeof st.inspectorOpen === 'boolean' ? st.inspectorOpen : s.inspectorOpen,
      activeAppId: (typeof st.activeAppId === 'string' && APP_BY_ID[st.activeAppId as ConsoleAppId])
        ? (st.activeAppId as ConsoleAppId)
        : s.activeAppId,
      windows:
        rawWindows && rawWindows.length > 0
          ? rawWindows.map((w) => ({
              ...w,
              ...clampWindowBounds(w.x ?? 24, w.y ?? 20, w.width ?? 820, w.height ?? 540),
            }))
          : s.windows,
      activeWindowId: typeof st.activeWindowId === 'string' ? st.activeWindowId : s.activeWindowId,
      shortcuts:
        st.shortcuts && typeof st.shortcuts === 'object'
          ? { ...DEFAULT_SHORTCUTS, ...(st.shortcuts as ShortcutMap) }
          : s.shortcuts,
      explorerBucketByWin:
        st.explorerBucketByWin && typeof st.explorerBucketByWin === 'object'
          ? (st.explorerBucketByWin as Record<string, string>)
          : s.explorerBucketByWin,
    }));
  },

  resetForAccountSwitch: () =>
    set({
      mode: 'workspace',
      inspectedObjectId: null,
      selectedObjectIds: [],
      explorerBucketByWin: {},
      explorerHistoryByWin: {},
      clipboard: null,
      windows: makeDefaultWindows(),
      activeAppId: 'explorer',
      activeWindowId: 'win-explorer-1',
    }),
}));
