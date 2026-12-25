import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  Archive,
  Bell,
  Code2,
  Command,
  FolderOpen,
  Globe,
  HardDrive,
  KeyRound,
  Layers,
  LayoutGrid,
  LogOut,
  Maximize2,
  Monitor,
  Moon,
  PanelBottom,
  PanelLeft,
  PanelRight,
  Play,
  RefreshCw,
  Search,
  Settings,
  Sun,
  Terminal as TerminalIcon,
  UploadCloud,
  Workflow,
  X,
} from 'lucide-react';
import { FormEvent, lazy, ReactNode, Suspense, useCallback, useEffect, useState } from 'react';
import { Group, Panel, Separator } from 'react-resizable-panels';
import {
  apiFetch,
  BackupRecord,
  Bucket,
  ConsoleAppId,
  DeploymentRecord,
  formatBytes,
  getErrorMessage,
  HealthResp,
  MeResp,
  OperatingMode,
  ProcessingJob,
  Project,
  SiteRecord,
  StorageObject,
  StorageProvider,
  SyncMapping,
  UsageResp,
} from './api';
import {
  IdentityWorkspacesApp,
  ProcessManagerApp,
  SettingsApp,
  TransfersApp,
  WorkspaceEventsApp,
} from './apps/OperationsApps';
import { AppLauncherModal } from './components/AppLauncherModal';
import { CommandPalette } from './components/CommandPalette';
import { ObjectInspector } from './components/ObjectInspector';
import { WindowManagerCanvas } from './components/WindowManagerCanvas';
import { useWorkspaceEvents } from './hooks/useWorkspaceEvents';
import { StowpostLogo } from './Logo';
import { APP_BY_ID } from './registry/appRegistry';
import { useWorkspaceStore, WindowInstance } from './store/workspaceStore';
import { clearTusCursors } from './tusClient';
import { DamSearchView } from './views/DamSearchView';
import {
  BackupsDiagnosticsView,
  ProvidersView,
  SitesDomainsView,
  SyncView,
} from './views/OperationsViews';
import { PoolsView } from './views/PoolsView';
import { WorkflowsPluginsView } from './views/WorkflowsPluginsView';

// Lazy-load heavy specialized workspaces (keeps initial console bundle lean)
const ExplorerApp = lazy(() =>
  import('./apps/ExplorerApp').then((m) => ({ default: m.ExplorerApp }))
);
const TerminalApp = lazy(() =>
  import('./apps/TerminalApp').then((m) => ({ default: m.TerminalApp }))
);
const CodeEditorApp = lazy(() =>
  import('./apps/CodeEditorApp').then((m) => ({ default: m.CodeEditorApp }))
);
const MediaPlayerApp = lazy(() =>
  import('./apps/MediaPlayerApp').then((m) => ({ default: m.MediaPlayerApp }))
);
const ResourceMonitorApp = lazy(() =>
  import('./apps/ResourceMonitorApp').then((m) => ({ default: m.ResourceMonitorApp }))
);

const queryClient = new QueryClient();

function AuthGate({ needsSetup, onDone }: { needsSetup: boolean; onDone: () => void }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('Administrator');
  const [workspaceName, setWorkspaceName] = useState('Default Workspace');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (needsSetup) {
        await apiFetch('/v1/auth/setup', {
          method: 'POST',
          body: JSON.stringify({
            email,
            password,
            display_name: displayName,
            workspace_name: workspaceName,
          }),
        });
      } else {
        await apiFetch('/v1/auth/login', {
          method: 'POST',
          body: JSON.stringify({ email, password }),
        });
      }
      onDone();
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main style={{ maxWidth: 420, margin: '64px auto', padding: 20 }}>
      <div className="panel">
        <div style={{ marginBottom: 14 }}>
          <StowpostLogo />
        </div>
        <h1 style={{ fontSize: 17, margin: '0 0 6px' }}>
          {needsSetup ? 'Initial Administrator Setup' : 'Sign in to STOWPOST Console'}
        </h1>
        <p className="muted" style={{ margin: '0 0 14px', fontSize: 12 }}>
          {needsSetup
            ? 'Create the local administrator account and default workspace.'
            : 'Authenticate with your self-hosted STOWPOST credentials.'}
        </p>
        <form onSubmit={submit} style={{ display: 'grid', gap: 10 }}>
          {needsSetup && (
            <>
              <label className="field">
                <span className="metric-label">Display Name</span>
                <input className="input" value={displayName} onChange={(e) => setDisplayName(e.target.value)} required />
              </label>
              <label className="field">
                <span className="metric-label">Workspace Name</span>
                <input className="input" value={workspaceName} onChange={(e) => setWorkspaceName(e.target.value)} required />
              </label>
            </>
          )}
          <label className="field">
            <span className="metric-label">Email</span>
            <input className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
          </label>
          <label className="field">
            <span className="metric-label">Password (min 8 chars)</span>
            <input
              className="input"
              type="password"
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>
          {error && (
            <div className="banner banner-error" role="alert" style={{ marginBottom: 0 }}>
              {error}
            </div>
          )}
          <button className="btn btn-primary" type="submit" disabled={busy}>
            {busy ? 'Authenticating...' : needsSetup ? 'Initialize STOWPOST' : 'Sign In'}
          </button>
        </form>
      </div>
    </main>
  );
}

const RAIL_SHORTCUTS: Array<{ appId: ConsoleAppId; title: string; icon: ReactNode }> = [
  { appId: 'explorer', title: 'STOWPOST Explorer', icon: <FolderOpen size={17} /> },
  { appId: 'dam-search', title: 'DAM & Search', icon: <Search size={17} /> },
  { appId: 'storage-pools', title: 'Storage Pools', icon: <Layers size={17} /> },
  { appId: 'providers', title: 'Providers', icon: <HardDrive size={17} /> },
  { appId: 'sites-manager', title: 'Sites & Domains', icon: <Globe size={17} /> },
  { appId: 'media-player', title: 'Media Player', icon: <Play size={17} /> },
  { appId: 'terminal', title: 'STOWPOST Terminal', icon: <TerminalIcon size={17} /> },
  { appId: 'code-editor', title: 'Code Editor', icon: <Code2 size={17} /> },
  { appId: 'resource-monitor', title: 'Resource Monitor', icon: <Activity size={17} /> },
  { appId: 'workflows-plugins', title: 'Workflows & Plugins', icon: <Workflow size={17} /> },
  { appId: 'backups-recovery', title: 'Backups & Recovery', icon: <Archive size={17} /> },
  { appId: 'api-keys', title: 'Workspaces & API Keys', icon: <KeyRound size={17} /> },
  { appId: 'settings', title: 'Settings & Shortcuts', icon: <Settings size={17} /> },
];

function VirtualConsoleShell() {
  const qc = useQueryClient();
  const {
    mode,
    setMode,
    theme,
    setTheme,
    density,
    sidebarCollapsed,
    toggleSidebar,
    bottomPanelOpen,
    bottomPanelTab,
    setBottomPanel,
    inspectorOpen,
    setInspectorOpen,
    inspectedObjectId,
    setInspectedObjectId,
    activeAppId,
    activeWindowId,
    windows,
    openApp,
    closeWindow,
    focusWindow,
    setExplorerBucket,
    resetLayout,
    exportSerializableState,
    hydratePreferences,
    resetForAccountSwitch,
  } = useWorkspaceStore();

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [launcherOpen, setLauncherOpen] = useState(false);
  const [damInitialQuery, setDamInitialQuery] = useState('');
  const [statusBanner, setStatusBanner] = useState<{ text: string; isError: boolean } | null>(null);
  const [isMobile, setIsMobile] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth <= 900 : false
  );

  const setStatus = useCallback((text: string, isError = false) => {
    setStatusBanner({ text, isError });
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    document.documentElement.setAttribute('data-density', density);
  }, [theme, density]);

  useEffect(() => {
    const onResize = () => {
      const mobile = window.innerWidth <= 900;
      setIsMobile(mobile);
      if (mobile && useWorkspaceStore.getState().inspectorOpen) {
        setInspectorOpen(false);
      }
    };
    onResize();
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [setInspectorOpen]);

  const health = useQuery({
    queryKey: ['health'],
    queryFn: () => apiFetch<HealthResp>('/v1/health'),
  });
  const me = useQuery({
    queryKey: ['me'],
    queryFn: () => apiFetch<MeResp>('/v1/auth/me'),
    enabled: Boolean(health.data && !health.data.needs_setup),
    retry: false,
  });

  const authed = Boolean(me.data);
  const { events: sseEvents, connected: sseConnected, clearEvents } = useWorkspaceEvents(authed);

  // Hydrate saved non-sensitive layout preferences per user + workspace
  const prefsQuery = useQuery({
    queryKey: ['console-preferences', me.data?.user_id, me.data?.workspace_id],
    queryFn: () =>
      apiFetch<{ mode?: OperatingMode; theme?: 'light' | 'dark'; density?: 'compact' | 'comfortable'; state?: Record<string, unknown> }>(
        '/v1/console/preferences'
      ),
    enabled: authed,
    retry: false,
  });

  useEffect(() => {
    if (prefsQuery.data) {
      hydratePreferences(prefsQuery.data);
    }
  }, [prefsQuery.data, hydratePreferences]);

  const savePreferences = useCallback(async () => {
    if (!authed) return;
    try {
      await apiFetch('/v1/console/preferences', {
        method: 'PUT',
        body: JSON.stringify({
          mode,
          theme,
          density,
          state: exportSerializableState(),
        }),
      });
      setStatus('Workspace layout & preferences saved.');
    } catch (err) {
      setStatus(getErrorMessage(err), true);
    }
  }, [authed, mode, theme, density, exportSerializableState, setStatus]);

  const usage = useQuery({
    queryKey: ['usage'],
    queryFn: () => apiFetch<UsageResp>('/v1/usage'),
    enabled: authed,
  });
  const projects = useQuery({
    queryKey: ['projects'],
    queryFn: () => apiFetch<Project[]>('/v1/projects'),
    enabled: authed,
  });
  const buckets = useQuery({
    queryKey: ['buckets'],
    queryFn: () => apiFetch<Bucket[]>('/v1/buckets'),
    enabled: authed,
  });
  const providers = useQuery({
    queryKey: ['providers'],
    queryFn: () => apiFetch<StorageProvider[]>('/v1/providers'),
    enabled: authed,
  });
  const objects = useQuery({
    queryKey: ['objects'],
    queryFn: () => apiFetch<{ items: StorageObject[] }>('/v1/objects?limit=200'),
    enabled: authed,
  });
  const sites = useQuery({
    queryKey: ['sites'],
    queryFn: () => apiFetch<SiteRecord[]>('/v1/sites'),
    enabled: authed,
  });
  const deployments = useQuery({
    queryKey: ['deployments'],
    queryFn: () => apiFetch<DeploymentRecord[]>('/v1/deployments'),
    enabled: authed,
  });
  const syncMappings = useQuery({
    queryKey: ['sync-mappings'],
    queryFn: () => apiFetch<SyncMapping[]>('/v1/sync/mappings'),
    enabled: authed,
  });
  const jobsQuery = useQuery({
    queryKey: ['jobs'],
    queryFn: () => apiFetch<ProcessingJob[]>('/v1/jobs'),
    enabled: authed,
  });
  const backupsQuery = useQuery({
    queryKey: ['backups'],
    queryFn: () => apiFetch<BackupRecord[]>('/v1/backups'),
    enabled: authed,
  });

  // Global keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      } else if (mod && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        toggleSidebar();
      } else if (mod && e.shiftKey && e.key.toLowerCase() === 'f') {
        e.preventDefault();
        openApp('dam-search');
      } else if (e.key === 'Escape') {
        setPaletteOpen(false);
        setLauncherOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [toggleSidebar, openApp]);

  const refreshAll = useCallback(() => {
    qc.invalidateQueries();
  }, [qc]);

  const reconcileQuotaAction = async () => {
    try {
      const res = await apiFetch<{ used_bytes?: number }>('/v1/workspaces/reconcile-quota', { method: 'POST' });
      setStatus(`Quota reconciled: ${formatBytes(res.used_bytes ?? 0)} used.`);
      refreshAll();
    } catch (err) {
      setStatus(getErrorMessage(err), true);
    }
  };

  const runGcAction = async () => {
    try {
      const res = await apiFetch<{ expired_objects?: number; cleaned_uploads?: number }>('/v1/temp/gc', { method: 'POST' });
      setStatus(`GC finished: ${res.expired_objects ?? 0} objects, ${res.cleaned_uploads ?? 0} stale uploads removed.`);
      refreshAll();
    } catch (err) {
      setStatus(getErrorMessage(err), true);
    }
  };

  if (health.isLoading) {
    return <div style={{ padding: 28 }}>Connecting to STOWPOST node...</div>;
  }

  if (health.isError) {
    return (
      <main style={{ maxWidth: 520, margin: '64px auto', padding: 20 }}>
        <div className="banner banner-error" role="alert">
          Unable to reach STOWPOST node: {getErrorMessage(health.error)}
        </div>
      </main>
    );
  }

  if (!me.data) {
    return <AuthGate needsSetup={Boolean(health.data?.needs_setup)} onDone={refreshAll} />;
  }

  const projectList = projects.data ?? [];
  const bucketList = buckets.data ?? [];
  const providerList = providers.data ?? [];
  const objectList = objects.data?.items ?? [];
  const siteList = sites.data ?? [];
  const inspectedObj = objectList.find((o) => o.id === inspectedObjectId) ?? null;

  const renderApplication = (appId: ConsoleAppId, winId = 'workspace-main', winProps: Record<string, unknown> = {}) => {
    switch (appId) {
      case 'explorer':
        return (
          <ExplorerApp
            winId={winId}
            userEmail={me.data!.email}
            projects={projectList}
            buckets={bucketList}
            providers={providerList}
            onStatus={setStatus}
          />
        );
      case 'storage-pools':
        return <PoolsView providers={providerList} onStatus={setStatus} />;
      case 'providers':
        return <ProvidersView providers={providerList} onStatus={setStatus} />;
      case 'dam-search':
        return (
          <DamSearchView
            initialQuery={damInitialQuery}
            onInspectObject={(obj) => setInspectedObjectId(obj.id)}
            onStatus={setStatus}
          />
        );
      case 'media-player':
        return (
          <MediaPlayerApp
            initialObjectId={(winProps.objectId as string | undefined) ?? inspectedObjectId}
            objects={objectList}
          />
        );
      case 'sites-manager':
        return (
          <SitesDomainsView
            projects={projectList}
            sites={siteList}
            deployments={deployments.data ?? []}
            onStatus={setStatus}
            onRefreshAll={refreshAll}
          />
        );
      case 'terminal':
        return <TerminalApp onStatus={setStatus} />;
      case 'code-editor':
        return (
          <CodeEditorApp
            initialObjectId={(winProps.objectId as string | undefined) ?? null}
            sites={siteList}
            onStatus={setStatus}
          />
        );
      case 'workflows-plugins':
        return <WorkflowsPluginsView onStatus={setStatus} />;
      case 'resource-monitor':
        return <ResourceMonitorApp />;
      case 'process-manager':
        return <ProcessManagerApp onStatus={setStatus} />;
      case 'transfers':
        return <TransfersApp onStatus={setStatus} />;
      case 'sync-manager':
        return (
          <SyncView
            buckets={bucketList}
            syncMappings={syncMappings.data ?? []}
            jobs={jobsQuery.data ?? []}
            onStatus={setStatus}
            onRefreshAll={refreshAll}
          />
        );
      case 'backups-recovery':
        return (
          <BackupsDiagnosticsView
            usage={usage.data}
            health={health.data}
            backups={backupsQuery.data ?? []}
            role={me.data!.role}
            onStatus={setStatus}
            onRefreshAll={refreshAll}
          />
        );
      case 'audit-notifications':
        return (
          <WorkspaceEventsApp
            events={sseEvents}
            sseConnected={sseConnected}
            onClearEvents={clearEvents}
          />
        );
      case 'api-keys':
        return (
          <IdentityWorkspacesApp
            me={me.data!}
            onStatus={setStatus}
            onWorkspaceSwitched={() => {
              clearTusCursors();
              resetForAccountSwitch();
              qc.clear();
              refreshAll();
            }}
          />
        );
      case 'settings':
        return <SettingsApp onSavePreferences={savePreferences} onStatus={(m) => setStatus(m)} />;
    }
  };

  const renderWindowApp = (win: WindowInstance) => (
    <Suspense fallback={<div className="muted">Loading {win.title}...</div>}>
      {renderApplication(win.appId, win.id, win.props)}
    </Suspense>
  );

  const activeWindow = windows.find((w) => w.id === activeWindowId) ?? windows[0];
  const activeModeAppId = activeWindow?.appId ?? activeAppId;

  return (
    <div className="vc-shell">
      <a href="#main-workarea" className="skip-link">
        Skip to console workspace
      </a>

      {/* Top System Header (44px) */}
      <header className="vc-header">
        <div className="vc-header-group">
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setLauncherOpen(true)}
            aria-label="Open Application Launcher"
          >
            <LayoutGrid size={13} /> Apps
          </button>
          <StowpostLogo />
        </div>

        <div className="vc-header-group">
          <div className="mode-switch mode-switch-desktop-only" role="group" aria-label="Operating mode">
            <button
              type="button"
              aria-pressed={mode === 'workspace'}
              onClick={() => setMode('workspace')}
            >
              Workspace
            </button>
            <button
              type="button"
              aria-pressed={mode === 'desktop'}
              onClick={() => setMode('desktop')}
            >
              Desktop
            </button>
            <button
              type="button"
              aria-pressed={mode === 'focus'}
              onClick={() => setMode('focus')}
            >
              Focus
            </button>
          </div>

          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setPaletteOpen(true)}
            aria-label="Command Palette (Ctrl+K)"
          >
            <Command size={12} /> <span className="kbd">Ctrl+K</span>
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={toggleSidebar}
            title="Toggle Resource Explorer (Ctrl+B)"
            aria-label="Toggle resource explorer"
          >
            <PanelLeft size={13} />
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setBottomPanel(!bottomPanelOpen, 'terminal')}
            title="Toggle Bottom Panel"
            aria-label="Toggle bottom terminal panel"
          >
            <PanelBottom size={13} />
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setInspectorOpen(!inspectorOpen)}
            title="Toggle Context Inspector"
            aria-label="Toggle context inspector"
          >
            <PanelRight size={13} />
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}
            aria-label="Toggle theme"
          >
            {theme === 'light' ? <Moon size={13} /> : <Sun size={13} />}
          </button>
          <button type="button" className="btn btn-sm" onClick={() => void savePreferences()}>
            Save Layout
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={async () => {
              clearTusCursors();
              resetForAccountSwitch();
              await apiFetch('/v1/auth/logout', { method: 'POST' }).catch(() => {});
              qc.clear();
              refreshAll();
            }}
            aria-label="Sign Out"
          >
            <LogOut size={13} />
          </button>
        </div>
      </header>

      {/* Main Body */}
      <div className="vc-body">
        {/* Left Navigation Rail (48px) */}
        <aside className="vc-rail" aria-label="Application rail">
          {RAIL_SHORTCUTS.map((item) => (
            <button
              key={item.appId}
              type="button"
              className="vc-rail-btn"
              title={item.title}
              aria-label={item.title}
              aria-current={activeModeAppId === item.appId ? 'page' : undefined}
              onClick={() => openApp(item.appId)}
            >
              {item.icon}
            </button>
          ))}
        </aside>

        {/* Operating Modes */}
        {mode === 'desktop' ? (
          <WindowManagerCanvas renderApp={renderWindowApp} />
        ) : mode === 'focus' ? (
          <main id="main-workarea" className="focus-stage">
            <div className="tab-strip">
              <strong style={{ fontSize: 12, paddingRight: 8 }}>
                Focus Mode — {APP_BY_ID[activeModeAppId]?.title}
              </strong>
              <button type="button" className="btn btn-sm" style={{ marginLeft: 'auto' }} onClick={() => setMode('workspace')}>
                Exit Focus Mode
              </button>
            </div>
            <div className="vc-workarea-scroll">
              {statusBanner && (
                <div className={`banner ${statusBanner.isError ? 'banner-error' : 'banner-ok'}`}>
                  <span>{statusBanner.text}</span>
                  <button type="button" className="btn btn-sm" onClick={() => setStatusBanner(null)}>
                    <X size={11} />
                  </button>
                </div>
              )}
              <Suspense fallback={<div className="muted">Loading application...</div>}>
                {renderApplication(activeModeAppId, activeWindow?.id ?? 'focus-main', activeWindow?.props ?? {})}
              </Suspense>
            </div>
          </main>
        ) : (
          /* Workspace Mode (Docked Resizable Panels) */
          <Group orientation="horizontal" style={{ flex: 1, minWidth: 0, minHeight: 0 }}>
            {!isMobile && !sidebarCollapsed && (
              <>
                <Panel defaultSize={240} minSize={180} maxSize={360} className="vc-sidebar-panel">
                  <nav className="vc-sidebar" aria-label="Resource explorer">
                    <div className="nav-group-label">Navigation</div>
                    <button type="button" className="nav-btn" onClick={() => openApp('explorer')}>
                      <FolderOpen size={13} /> Home / Buckets
                    </button>
                    <button type="button" className="nav-btn" onClick={() => openApp('dam-search')}>
                      <Search size={13} /> Search &amp; Collections
                    </button>
                    <button type="button" className="nav-btn" onClick={() => openApp('transfers')}>
                      <UploadCloud size={13} /> Active Transfers
                    </button>

                    <div className="nav-group-label">Buckets ({bucketList.length})</div>
                    {bucketList.map((b) => (
                      <button
                        key={b.id}
                        type="button"
                        className="nav-btn"
                        onClick={() => {
                          const winId = openApp('explorer');
                          setExplorerBucket(`${winId}:left`, b.id);
                          setExplorerBucket('workspace-main:left', b.id);
                        }}
                      >
                        <HardDrive size={12} /> {b.name}
                      </button>
                    ))}

                    <div className="nav-group-label">Providers ({providerList.length})</div>
                    {providerList.map((p) => (
                      <button
                        key={p.id}
                        type="button"
                        className="nav-btn"
                        onClick={() => openApp('providers')}
                      >
                        <span className={`badge ${p.health_status === 'healthy' ? 'badge-ok' : 'badge-warn'}`}>
                          {p.kind}
                        </span>
                        <span>{p.name}</span>
                      </button>
                    ))}
                  </nav>
                </Panel>
                <Separator className="panel-resize-handle" />
              </>
            )}

            <Panel minSize={isMobile ? 200 : 320}>
              <Group orientation="vertical">
                <Panel minSize={240}>
                  <main id="main-workarea" className="vc-workspace-pane">
                    {/* Open Application Tabs */}
                    <div className="tab-strip" role="tablist" aria-label="Open workspace applications">
                      {windows.map((w) => (
                        <div key={w.id} style={{ display: 'inline-flex', alignItems: 'center' }}>
                          <button
                            type="button"
                            role="tab"
                            aria-selected={w.id === activeWindow?.id}
                            className={`tab-pill ${w.id === activeWindow?.id ? 'tab-pill-active' : ''}`}
                            onClick={() => focusWindow(w.id)}
                          >
                            {w.title}
                          </button>
                          {windows.length > 1 && (
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => closeWindow(w.id)}
                              aria-label={`Close ${w.title}`}
                            >
                              <X size={10} />
                            </button>
                          )}
                        </div>
                      ))}
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ marginLeft: 'auto' }}
                        onClick={() => setMode('focus')}
                        title="Expand active tab to Focus Mode"
                      >
                        <Maximize2 size={11} /> Focus
                      </button>
                    </div>

                    <div className="vc-workarea-scroll">
                      {statusBanner && (
                        <div
                          className={`banner ${statusBanner.isError ? 'banner-error' : 'banner-ok'}`}
                          role={statusBanner.isError ? 'alert' : 'status'}
                        >
                          <span style={{ wordBreak: 'break-word' }}>{statusBanner.text}</span>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => setStatusBanner(null)}
                            aria-label="Dismiss notification"
                          >
                            <X size={11} />
                          </button>
                        </div>
                      )}

                      <Suspense fallback={<div className="muted">Loading module...</div>}>
                        {renderApplication(
                          activeModeAppId,
                          activeWindow?.id ?? 'workspace-main',
                          activeWindow?.props ?? {}
                        )}
                      </Suspense>
                    </div>
                  </main>
                </Panel>

                {bottomPanelOpen && (
                  <>
                    <Separator className="panel-resize-handle-h" />
                    <Panel defaultSize={240} minSize={140} maxSize={420}>
                      <section className="vc-bottom-panel" aria-label="Operational bottom panel">
                        <div className="tab-strip">
                          <button
                            type="button"
                            className={`tab-pill ${bottomPanelTab === 'terminal' ? 'tab-pill-active' : ''}`}
                            onClick={() => setBottomPanel(true, 'terminal')}
                          >
                            Terminal
                          </button>
                          <button
                            type="button"
                            className={`tab-pill ${bottomPanelTab === 'transfers' ? 'tab-pill-active' : ''}`}
                            onClick={() => setBottomPanel(true, 'transfers')}
                          >
                            Transfers
                          </button>
                          <button
                            type="button"
                            className={`tab-pill ${bottomPanelTab === 'events' ? 'tab-pill-active' : ''}`}
                            onClick={() => setBottomPanel(true, 'events')}
                          >
                            Events ({sseEvents.length})
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm"
                            style={{ marginLeft: 'auto' }}
                            onClick={() => setBottomPanel(false)}
                            aria-label="Close bottom panel"
                          >
                            <X size={11} />
                          </button>
                        </div>
                        <div style={{ flex: 1, overflow: 'auto', padding: 8 }}>
                          <Suspense fallback={<div className="muted">Loading panel...</div>}>
                            {bottomPanelTab === 'terminal' ? (
                              <TerminalApp onStatus={setStatus} />
                            ) : bottomPanelTab === 'transfers' ? (
                              <TransfersApp onStatus={setStatus} />
                            ) : (
                              <WorkspaceEventsApp
                                events={sseEvents}
                                sseConnected={sseConnected}
                                onClearEvents={clearEvents}
                              />
                            )}
                          </Suspense>
                        </div>
                      </section>
                    </Panel>
                  </>
                )}
              </Group>
            </Panel>

            {!isMobile && inspectorOpen && (
              <>
                <Separator className="panel-resize-handle" />
                <Panel defaultSize={320} minSize={240} maxSize={460} className="vc-inspector-panel">
                  <aside className="vc-inspector-pane" aria-label="Context Inspector">
                    <ObjectInspector
                      object={inspectedObj}
                      providers={providerList}
                      onClose={() => setInspectorOpen(false)}
                      onStatus={setStatus}
                      onOpenInEditor={(obj) =>
                        openApp('code-editor', { title: obj.object_key, props: { objectId: obj.id }, newInstance: true })
                      }
                      onOpenInMediaPlayer={(obj) =>
                        openApp('media-player', { title: obj.object_key, props: { objectId: obj.id }, newInstance: true })
                      }
                    />
                  </aside>
                </Panel>
              </>
            )}
          </Group>
        )}
      </div>

      {/* Mobile Bottom Navigation (< 900px) */}
      <nav className="mobile-bottom-nav" aria-label="Mobile navigation">
        <button
          type="button"
          className="mobile-bottom-btn"
          aria-current={activeModeAppId === 'explorer' ? 'page' : undefined}
          onClick={() => openApp('explorer')}
        >
          <FolderOpen size={16} />
          <span>Explorer</span>
        </button>
        <button
          type="button"
          className="mobile-bottom-btn"
          onClick={() => setLauncherOpen(true)}
        >
          <LayoutGrid size={16} />
          <span>Apps</span>
        </button>
        <button
          type="button"
          className="mobile-bottom-btn"
          aria-current={activeModeAppId === 'terminal' ? 'page' : undefined}
          onClick={() => openApp('terminal')}
        >
          <TerminalIcon size={16} />
          <span>Terminal</span>
        </button>
        <button
          type="button"
          className="mobile-bottom-btn"
          aria-current={activeModeAppId === 'sites-manager' ? 'page' : undefined}
          onClick={() => openApp('sites-manager')}
        >
          <Globe size={16} />
          <span>Sites</span>
        </button>
        <button
          type="button"
          className="mobile-bottom-btn"
          aria-current={activeModeAppId === 'settings' ? 'page' : undefined}
          onClick={() => openApp('settings')}
        >
          <Monitor size={16} />
          <span>Console</span>
        </button>
      </nav>

      {/* Persistent Bottom Status Bar (24px) */}
      <footer className="vc-statusbar">
        <div className="vc-header-group">
          <span className="vc-status-item">
            <span className={`badge ${sseConnected ? 'badge-ok' : 'badge-warn'}`}>
              {sseConnected ? 'LIVE SSE' : 'POLLING'}
            </span>
          </span>
          <span className="vc-status-item">
            {me.data.email} ({me.data.role})
          </span>
          <span className="vc-status-item">
            Storage: {formatBytes(usage.data?.stored_bytes ?? 0)} / {formatBytes(usage.data?.quota_bytes ?? 0)}
          </span>
        </div>
        <div className="vc-header-group">
          <button
            type="button"
            className="btn btn-sm"
            style={{ height: 18, padding: '0 6px', fontSize: 10 }}
            onClick={() => openApp('audit-notifications')}
          >
            <Bell size={10} /> {sseEvents.length}
          </button>
          <span className="vc-status-item">Node v{health.data?.version}</span>
          <span className="vc-status-item">
            <RefreshCw size={10} /> Queued: {usage.data?.queued_jobs ?? 0}
          </span>
        </div>
      </footer>

      <AppLauncherModal
        open={launcherOpen}
        onClose={() => setLauncherOpen(false)}
        onLaunch={(id, newInst) => openApp(id, { newInstance: newInst })}
      />

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onLaunchApp={(appId, opts) => openApp(appId, opts)}
        onInspectObject={(obj) => setInspectedObjectId(obj.id)}
        onOpenSearchInDam={(q) => {
          setDamInitialQuery(q);
          openApp('dam-search');
        }}
        onSwitchMode={setMode}
        onToggleTheme={() => setTheme(theme === 'light' ? 'dark' : 'light')}
        onReconcileQuota={() => void reconcileQuotaAction()}
        onRunGc={() => void runGcAction()}
        onResetLayout={resetLayout}
      />
    </div>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <VirtualConsoleShell />
    </QueryClientProvider>
  );
}
