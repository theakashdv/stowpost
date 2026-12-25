# STOWPOST Console V5.0 — Known Issues & Platform Scope

- **Browser Engines:** Playwright verification in the local Windows environment runs against installed Google Chrome (`Chromium`); Firefox and WebKit engines are absent offline (`NOT RUN`).
- **Unavailable Hardware Telemetry:** Windows host telemetry reports real physical RAM and process RSS via Kernel32/PSAPI (`GlobalMemoryStatusEx`, `GetProcessMemoryInfo`); `os.getloadavg()` is unavailable on Windows (`null` displayed as `"Unavailable"` cleanly without fabrication).
- **Remote Provider Capacity:** Providers without explicit capacity endpoints display measured/known metrics only (`null` where unsupported).
- **Terminal Security Boundary:** `STOWPOST Terminal` (`@xterm/xterm`) executes strictly allowlisted, permission-checked server application commands (`POST /v1/terminal/execute`) and never exposes a raw OS shell.
