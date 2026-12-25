# STOWPOST Console V5.0 — Architecture

- **Product:** STOWPOST Console (`@stowpost/console`)
- **Desktop Shell:** `apps/console/src/App.tsx` supporting **Workspace**, **Desktop**, and **Focus** operating modes without losing open windows, selected objects, directory history, or active background state.
- **Window Management & Layout State:** `apps/console/src/store/workspaceStore.ts` (`zustand`), `apps/console/src/components/WindowManagerCanvas.tsx` (`react-rnd`), and `react-resizable-panels` (`Group`, `Panel`, `Separator`).
- **Application Launcher & Registry:** `apps/console/src/registry/appRegistry.ts` and `apps/console/src/components/AppLauncherModal.tsx` covering 17 real applications across `STORAGE`, `HOSTING`, `MEDIA`, `DEVELOPMENT`, `SYSTEM`, and `ADMINISTRATION`.
- **Lazy-Loaded Applications:**
  - `src/apps/ExplorerApp.tsx`: `@tanstack/react-virtual`, `@tanstack/react-table`, `@dnd-kit/core`, `@uppy/core` + `@uppy/tus` + `src/tusClient.ts`.
  - `src/apps/TerminalApp.tsx`: `@xterm/xterm` + `@xterm/addon-fit` executing registered commands via `POST /v1/terminal/execute`.
  - `src/apps/CodeEditorApp.tsx`: Self-hosted `monaco-editor` + `@monaco-editor/react` with optimistic `expected_version_id` conflict checks and static site publishing (`POST /v1/sites/{id}/files-deploy`).
  - `src/apps/MediaPlayerApp.tsx`: `hls.js` + responsive WebP/AVIF transformation controls.
  - `src/apps/ResourceMonitorApp.tsx`: `uplot` time-series telemetry backed by `GET /v1/system/metrics`.
  - `src/apps/OperationsApps.tsx`: TUS Transfers, Background Process controls, SSE + Audit events, Workspace Switcher, API Keys, and Shortcut Editor.
- **Real-Time Events:** `core/events/bus.py` (`WorkspaceEventBus`) streamed over authenticated SSE (`GET /v1/events/stream`) with `Last-Event-ID` replay and `/v1/events/history` polling fallback (`src/hooks/useWorkspaceEvents.ts`).
