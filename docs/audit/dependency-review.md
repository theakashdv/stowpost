# Dependency & License Review (v1.0.0 Baseline)

- **Core License:** `GPL-3.0-only` (upstream `Telegram-Drive` attribution preserved in `NOTICE`).
- **Python Runtime Dependencies (`requirements.txt`):** `fastapi` (MIT), `uvicorn` (BSD-3-Clause), `python-multipart` (Apache-2.0), `pydantic` (MIT), `pillow` (HPND/MIT-CMU), `cryptography` (Apache-2.0/BSD-3-Clause), `argon2-cffi` (MIT), `httpx` (BSD-3-Clause), `pyyaml` (MIT), `prometheus-client` (Apache-2.0), `defusedxml` (PSF-2.0). All OSI-approved GPLv3-compatible.
- **Console Dependencies (`apps/console/package.json`):** `react`/`react-dom` (MIT), `@tanstack/react-query` (MIT), `lucide-react` (ISC), `vite`/`typescript` (MIT/Apache-2.0). `npm audit` reported `0 vulnerabilities` at install.
- **Unused / Redundant Dependency Check:** All declared packages in `requirements.txt` and `apps/console/package.json` are directly imported by runtime modules or test suites (`pytest`). `packages/sdk-js` uses standard browser/Node `fetch` with zero third-party runtime dependencies.
