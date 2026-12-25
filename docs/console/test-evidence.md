# STOWPOST Console V5.0 — Test Evidence

## 1. Frontend Build & Typecheck (`apps/console`)
- Command: `npm run build --prefix .\stowpost\apps\console`
- Result: **PASS** (`tsc -b && vite build`, `3130 modules transformed`, exit code `0`).
- Entry & Lazy Chunks:
  - `dist/assets/index-C1gqHDeI.js` (`343.63 kB` / `96.06 kB` gzip)
  - `dist/assets/vendor-react-Cj0OJiQG.js` (`77.05 kB` / `21.58 kB` gzip)
  - `dist/assets/vendor-windowing-EmhuGXyF.js` (`209.98 kB` / `66.60 kB` gzip)
  - `dist/assets/ExplorerApp-Dx8PUaJR.js` (`115.20 kB` / `32.19 kB` gzip)
  - `dist/assets/vendor-uppy-DAhQPjCB.js` (`115.16 kB` / `34.07 kB` gzip)
  - `dist/assets/TerminalApp-DkpJBfmt.js` (`4.55 kB`) + `dist/assets/vendor-terminal-CRPy65hj.js` (`334.21 kB`)
  - `dist/assets/CodeEditorApp-CmcKqe_s.js` (`4.93 kB`) + `dist/assets/vendor-editor-6XI8QLF6.js` (`4,252.50 kB`)

## 2. Backend V5 + Storage Integration Pytest Suite
- Command: `.\stowpost\.venv\Scripts\python.exe -m pytest stowpost/tests -v --rootdir=stowpost -c stowpost/pyproject.toml`
- Result: **PASS (`14/14` passed, `0` failed in `22.28s`)**, including:
  - `test_v5_console_terminal_editor_metrics_workspaces_and_prefs` (SSE event bus history, OS metrics, `/v1/terminal/execute`, scoped API key denial, text editor optimistic `409` conflict, version list & restore, rename, `files-deploy` & site diff compare, console preferences secret redaction, multi-workspace switch, job retry/cancel)
  - `test_p04_startup_and_p05_p11_worker_lease_recovery`
  - `test_p27_p28_p29_interrupted_37pct_resume_delivery_and_restore`

## 3. Real Chrome Playwright Browser E2E Verification
- Script: `tests/e2e/playwright_v5_acceptance.mjs` against live `uvicorn` (`STOWPOST_E2E_URL=http://127.0.0.1:18080`, disposable temp data dir, `C:\Program Files\Google\Chrome\Application\chrome.exe`)
- Result: **PASS** (exit code `0`, `0` console errors, `0` uncaught page errors)
- Verified user flows in rendered Chromium:
  1. Clean-install administrator setup (`POST /v1/auth/setup`)
  2. Workspace Mode -> Desktop Mode -> Application Launcher -> dual tiled `STOWPOST Explorer` windows
  3. Project creation -> public bucket creation -> file upload + live SSE event update -> Object Inspector inspection
  4. Bottom panel Virtual Terminal (`@xterm/xterm`) executing `stowpost doctor` against real backend
  5. Chunked TUS resumable upload (`384 KiB`) completing via `POST`/`PATCH /v1/tus`
  6. `Ctrl+K` `cmdk` Global Command Palette
  7. Saving non-sensitive layout preferences (`PUT /v1/console/preferences`) + full browser reload persistence
  8. Mobile viewport adaptation (`390x844`) & Dark theme toggle (`#111315`)
- Screenshots saved in `docs/console/screenshots/`: `01-workspace-mode.png`, `02-desktop-dual-explorer.png`, `03-terminal-and-explorer.png`, `04-command-palette.png`, `05-mobile-responsive.png`, `06-dark-theme.png`.

## 4. Unverified / Blocked Checks
- Firefox & WebKit browser engines: **NOT RUN** (absent offline).
- Docker Compose multi-container run: **BLOCKED** (`docker` CLI not installed on host).
- External SeaweedFS / Ceph / R2 / live Telegram MTProto accounts: **NOT RUN**.
