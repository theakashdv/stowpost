# Feature Inventory (Pre-v2.0 Baseline)

| Feature | In Docs | In Source | Operational Locally | Integration Tested | Verified vs Real External Provider | Ready for Release |
|---|---|---|---|---|---|---|
| First-run setup, Argon2id auth, sessions, API keys | Yes | Yes | Yes | Yes (`pytest`) | N/A (local) | Yes |
| Local filesystem storage (`LocalStorageProvider`) | Yes | Yes | Yes | Yes (`pytest`) | N/A (local) | Yes |
| S3-compatible server API (`/s3/*`) | Yes | Yes | Yes | Yes (`pytest`) | No (`awscli`/`rclone` not run) | Beta |
| S3 external storage provider (`providers/s3`) | Yes | Yes | Code complete | No | No (no live MinIO/R2) | Unverified externally |
| Optional Telegram provider + `TDENC2`/`TDMP1` | Yes | Yes | Partial (no live MTProto loop) | Yes (vectors, `TDMP1`, limits) | No (no live Telegram session) | Partial |
| WebDAV server (`/dav/*`) | Yes | Yes | Yes | Yes (`pytest`) | No (Explorer/Finder not run) | Beta |
| Bounded image delivery (`/images/*`) | Yes | Yes | Yes | Yes (`pytest`) | N/A (local) | Yes |
| Video HTTP Range (`206`/`416`) & FFmpeg HLS | Yes | Yes | Yes | Yes (`pytest` + real FFmpeg) | N/A (local) | Yes |
| Static website ZIP deploy, SPA fallback, rollback | Yes | Yes | Yes | Yes (`pytest`) | No (live TLS DNS not run) | Yes (HTTP) |
| Temporary TTL objects & GC | Yes | Yes | Yes | Yes (`pytest`) | N/A (local) | Yes |
| 3-tree Folder Sync & mass-deletion guard | Yes | Yes | Yes | Yes (`pytest`) | N/A (local) | Yes |
| Backup & isolated SHA-256 restore verification | Yes | Yes | Yes | Yes (`pytest`) | N/A (local) | Yes |
| Web Console (`apps/console`) | Yes | Yes | Yes (served at `/`) | Build verified (`vite build`) | No (Playwright not run) | Beta |
| CLI (`apps/cli`) & Python SDK | Yes | Yes | Yes | Yes (live `uvicorn`) | N/A | Yes |
| JS/TS SDK (`packages/sdk-js`) | Yes | Yes | Code complete | No | No | Unverified |
| Docker / Compose / Caddy / K8s | Yes | Yes | Config complete | No (`docker` missing on host) | No | Unverified |
| Storage Pools & Placement Engine | v2 Spec | **No** | No | No | No | Not Implemented |
| DAM (Collections, Tags, Batch Ops) | v2 Spec | **No** | No | No | No | Not Implemented |
| Search Operators (`type:`, `size:>`, etc.) | v2 Spec | **No** | No | No | No | Not Implemented |
| Declarative Automation Workflows | v2 Spec | **No** | No | No | No | Not Implemented |
| MCP Server & Plugin Architecture | v2 Spec | **No** | No | No | No | Not Implemented |
| Portability Export/Import Bundle | v2 Spec | **No** | No | No | No | Not Implemented |
