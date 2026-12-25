# Performance Measurements Ledger

| Version | Dataset | Transport | Metadata List p50 / p95 | Cached Image p50 / p95 | Notes |
|---|---|---|---:|---:|---|
| v1.0.0 | 200 objects, 1 PNG | FastAPI `TestClient` | `10.15 ms` / `12.28 ms` | `9.57 ms` / `12.47 ms` | Windows 11 AMD64, Python 3.12.10, SQLite WAL |
| v2.0.0 | 200 objects, 1 PNG | FastAPI `TestClient` | `8.46 ms` / `12.85 ms` | `6.35 ms` / `7.97 ms` | Post cache-first `/images/` fix & security indexes |
