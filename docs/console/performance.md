# STOWPOST Console V5.0 — Performance & Bundle Architecture

Initial bundle stays lightweight by splitting heavy subsystems into on-demand Vite chunks (`apps/console/vite.config.ts`) loaded via `React.lazy`:

- Initial core shell + vendor React chunk + UI components loaded upfront.
- Lazy-loaded on demand when opened:
  - `monaco-editor` + `@monaco-editor/react` (Configuration & Code Editor)
  - `@xterm/xterm` + `@xterm/addon-fit` (STOWPOST Terminal)
  - `hls.js` + `uplot` (Media Player & System Resource Monitor)
  - `@uppy/core` + `@uppy/tus` + `@tanstack/react-virtual` (STOWPOST Explorer)
- Directory tables virtualize rows at `32px` (compact) or `40px` (comfortable) via `@tanstack/react-virtual` to avoid rendering full DOM nodes for large buckets.
- Background telemetry polling throttles automatically when `document.hidden` is true (`30s` instead of `5s`), and a single shared `EventSource` SSE connection serves all open windows.
