# Testing & Release Validation

## Suites Implemented
- `tests/e2e/test_acceptance_scenario.py`: Executes the complete 30-step end-to-end acceptance workflow (first-run setup, local & optional Telegram provider health, project/buckets, WebP image transformation + ETag `304`, FFmpeg MP4 creation + HTTP `206`/`416` Range streaming + HLS transcode + poster, private bucket `401` denial, share expiration `410`, temp TTL GC, static ZIP deploy + SPA fallback + rollback, restart persistence, backup & isolated restore SHA-256 verification).
- `tests/integration/test_storage_s3_webdav_sync.py`: S3 subset (`PutObject`, `ListObjectsV2`, `CopyObject`, multipart upload, Unicode/Tamil keys, zero-byte files), WebDAV (`OPTIONS`, `PUT`, `PROPFIND`, `GET`), provider migration without ID change, zip-slip refusal, and 3-tree sync + mass-deletion guard.
- `tests/compatibility/test_tdenc2_tdmp1.py`: Decrypts upstream `Telegram-Drive` frozen `TDENC2` vectors (`current-envelope.tdenc`, `v3.9.8-envelope.tdenc`), encrypt/decrypt tamper rejection, `TDMP1` manifest validation, E.164 phone checks, and `FLOOD_WAIT` / 2 GB cap checks.
- `tests/integration/test_cli_and_sdk.py`: Live `uvicorn` HTTP server validation for `stowpost` CLI and `stowpost_sdk.StowpostClient`.
- `tests/performance/benchmark_local.py`: Reproducible local benchmark for metadata listing and cached image latency.

## Run Locally
```bash
.venv/Scripts/python -m pytest tests -v
.venv/Scripts/python tests/performance/benchmark_local.py
npm --prefix apps/console run build
```
