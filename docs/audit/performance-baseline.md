# Performance Baseline (`v1.0.0`)

Executed `2026-12-25` via `stowpost/.venv/Scripts/python.exe stowpost/tests/performance/benchmark_local.py`:
- **Environment:** Windows 11 (`10.0.26200-SP0`), `AMD64`, Python `3.12.10`, SQLite `3.49.1` WAL, FastAPI `TestClient` (in-process ASGI).
- **Dataset:** `200` seeded objects + `1` `640x480` PNG image; `30` sequential probes per metric.
- **Measured Results:**
  - Seed 200 objects: `3.254 s`
  - `GET /v1/objects?limit=50` `p50`: `10.15 ms` | `p95`: `12.28 ms`
  - Cached `/images/{id}?w=200&format=webp` `p50`: `9.57 ms` | `p95`: `12.47 ms`
- **Known Measurement Gaps:** 10k/100k object benchmarks and concurrent multi-client load benchmarks (`k6`) are `NOT RUN` at baseline.
