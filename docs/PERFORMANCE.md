# Performance Engineering & Measured Benchmarks

## Reproducible Local Benchmark (`tests/performance/benchmark_local.py`)

Measured on `2026-12-25` via `stowpost/.venv/Scripts/python.exe stowpost/tests/performance/benchmark_local.py`:

- **Environment:** Python `3.12.10`, `Windows-11-10.0.26200-SP0`, `AMD64`
- **Transport:** FastAPI `TestClient` (in-process ASGI, warm local temp directory, SQLite WAL)
- **Dataset:** `200` seeded objects + `1` PNG image (`640x480`), `30` sequential requests per metric

| Metric | Measured Result | Engineering Target | Scope & Caveats |
|---|---:|---:|---|
| Seed 200 objects | `3.254 s` | — | Local NVMe/SSD temp filesystem |
| Metadata list `p50` | `10.15 ms` | — | 50-item page, SQLite WAL |
| Metadata list `p95` | `12.28 ms` | `< 200 ms` | Measured on 200-object dataset; 100k-object benchmark is `NOT RUN` |
| Cached WebP image `p50` | `9.57 ms` | — | Cache HIT from `media_cache_root` |
| Cached WebP image `p95` | `12.47 ms` | `< 300 ms` | Single-client warm cache; high-concurrency k6 load test is `NOT RUN` |

## Architecture Safeguards Implemented
- Streaming `64 KiB` chunked file I/O for uploads, downloads, and HTTP `Range` (`206`/`416`) media delivery (bounded memory, no full-file buffering).
- Deterministic SHA-256 cache keys for image variants with explicit invalidation on replace/delete.
- Cursor-based pagination (`created_at < cursor`) and SQLite `FTS5` full-text search index (`objects_fts`).
- Non-upscaling HLS transcoding (`360p`–`2160p`) capped at 3 ladder rungs per video by default.
