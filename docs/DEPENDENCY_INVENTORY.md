# Dependency & License Inventory

All STOWPOST core source code is licensed under **GPL-3.0-only**. Runtime dependencies use OSI-approved permissive licenses compatible with GPLv3 redistribution.

## Python Backend (`requirements.txt`)
| Package | License | Purpose |
|---|---|---|
| `fastapi` | MIT | Versioned `/v1` REST API & OpenAPI 3.1 schema |
| `uvicorn` | BSD-3-Clause | ASGI server |
| `python-multipart` | Apache-2.0 | Streaming multipart file uploads |
| `pydantic` | MIT | Request/response validation |
| `pillow` | MIT-CMU / HPND | Bounded image transforms, EXIF orientation, WebP/AVIF |
| `cryptography` | Apache-2.0 / BSD-3-Clause | ChaCha20Poly1305, HKDF, HMAC, Fernet secret sealing |
| `argon2-cffi` | MIT | Argon2id password hashing & TDENC2 key derivation |
| `httpx` | BSD-3-Clause | Async S3 SigV4 HTTP client & integration tests |
| `pyyaml` | MIT | Configuration parsing |
| `prometheus-client` | Apache-2.0 | `/metrics` Prometheus exposition |
| `defusedxml` | PSF-2.0 | XXE-safe XML parsing for S3 and WebDAV |
| `pytest` (dev) | MIT | Automated test runner |

## Web Console (`apps/console/package.json`)
| Package | License | Purpose |
|---|---|---|
| `react`, `react-dom` | MIT | UI component runtime |
| `@tanstack/react-query` | MIT | API state synchronization & caching |
| `lucide-react` | ISC | Restrained UI iconography |
| `vite`, `typescript` | MIT / Apache-2.0 | Build & strict type checking |
