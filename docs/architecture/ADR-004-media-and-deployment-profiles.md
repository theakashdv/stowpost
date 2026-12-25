# ADR-004: Media Pipelines, Temporary Lifecycle & Deployment Profiles

- **Status:** Accepted
- **Date:** 2026-12-25
- **Owner:** Video Streaming Engineer, Image Processing Engineer & Infrastructure Engineer

## Image Delivery Pipeline (`core/media/images.py`)
- Preserves original bytes unmodified under the object's storage provider.
- Supports query transformations: `w`, `h`, `fit` (`contain`, `cover`, `scale-down`), `format` (`webp`, `avif`, `jpeg`, `png`, `original`), `q` (`1..100`), `strip` (EXIF metadata removal), and automatic `Accept` header format negotiation (`format=auto`).
- Applies EXIF orientation before resizing.
- Caches variants by deterministic SHA-256 cache key `(object_id, version_id, w, h, fit, format, q, strip)` with `ETag`, `Cache-Control`, and explicit invalidation on object replace/delete.

## Video Streaming Pipeline (`core/media/video.py`)
- Uses `ffprobe` for exact container/codec/width/height/duration inspection.
- Supports immediate streaming via HTTP `Range` (`206 Partial Content`, `416 Range Not Satisfiable`, `Accept-Ranges: bytes`, `Content-Range`, `ETag`, `If-Range`/`If-None-Match`) directly over chunked provider streams—never buffering entire multi-hundred-MB files in RAM.
- Optional background transcode/HLS job generates poster frame + adaptive HLS variants (`360p`, `480p`, `720p`, `1080p`, `1440p`, `2160p`) **without upscaling** above source height, and prefers remuxing (`-c copy -movflags +faststart`) when codec/container is already H.264/AAC compatible.
- Private videos enforce bearer/cookie/signed-token authorization on both the master/media `.m3u8` playlists and every `.ts`/`.m4s` segment.

## Deployment Profiles
- **Profile A (Local):** SQLite (WAL + FTS5) + Local FS + in-process asyncio worker loop + bounded in-memory TTL cache. Zero external dependencies.
- **Profile B (Self-Hosted):** Docker Compose + PostgreSQL + Valkey + Caddy reverse proxy + STOWPOST API/Gateway + dedicated Worker process.
- **Profile C (Distributed):** Multi-replica API + horizontally scaled Workers + PostgreSQL + S3-compatible shared storage + Prometheus/Grafana + optional Kubernetes manifests.
