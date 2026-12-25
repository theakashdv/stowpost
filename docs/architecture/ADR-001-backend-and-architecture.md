# ADR-001: Modular Monolith Backend & Primary Language Selection

- **Status:** Accepted
- **Date:** 2026-12-25
- **Owner:** Principal Software Architect

## Context

Section 06 of the STOWPOST specification requires selecting between **Rust Axum** and **Python FastAPI** for the primary backend after repository inspection, starting with a modular monolith and independently executable background workers.

Audit findings:
1. Upstream `Telegram-Drive` uses Rust + Tauri 2 for a single-user desktop GUI, tightly coupled to `tauri::AppHandle`, desktop OS keyrings, and loopback-only Actix endpoints.
2. On the target engineering host (`Windows AMD64`), `cargo`/`rustc` and `docker` are not installed, while `Python 3.12.10` (`sqlite3 3.49.1`), `Node v26.15.0`, `FFmpeg`, and `FFprobe` are installed and operational.
3. STOWPOST requires rapid delivery of a broad set of verified infrastructure capabilities: multi-tenant RBAC, REST `/v1` API + OpenAPI 3.1, S3-compatible subset, WebDAV, public static site hosting gateway, image transformation pipeline, FFmpeg/HLS video pipeline, temporary object TTL garbage collection, 3-tree sync, CLI, and Python/JS SDKs.

## Decision

1. **Primary Backend & Workers:** **Python 3.12 + FastAPI + Uvicorn + Pydantic v2 + SQLite (Profile A) / PostgreSQL (Profile B/C)** arranged as a **modular monolith** (`server/api`, `server/gateway`, `server/workers`) backed by cohesive domain packages under `core/` and `providers/`.
2. **Media Processing:**
   - **Images:** `Pillow` (with EXIF orientation correction, WebP/AVIF/JPEG/PNG/GIF encoding, bounded pixel & dimension limits) + deterministic on-disk variant cache + optional `FFmpeg` fallback for HEIC/HEIF.
   - **Video:** Direct subprocess orchestration of `ffprobe` and `ffmpeg` for metadata probing, fast-start MP4 remuxing, poster extraction, and non-upscaling HLS (`360p`–`2160p`) generation, plus streaming byte-range (`206`/`416`) delivery directly from storage providers.
3. **Frontend Console:** **React 19 + TypeScript + Vite + TanStack Query** (`apps/console`), built to static assets and optionally served directly by STOWPOST or Caddy/Nginx.
4. **Telegram Compatibility:** Implement `providers/telegram/` with an explicit `StorageProvider` capability contract, `TDENC2` binary envelope compatibility (`cryptography` XChaCha20-Poly1305 + `argon2-cffi`), `TDMP1` manifest validation, `FLOOD_WAIT` backoff, and optional `telethon` MTProto transport—while keeping STOWPOST 100% functional without Telegram.

## Consequences

- **Positive:** Immediate end-to-end compilation-free execution, testing, and verification on the target host and in standard Linux/Docker deployments; clean separation of API, Gateway, and Workers; zero coupling to desktop Tauri APIs.
- **Trade-off:** CPU-bound byte streaming in Python requires careful async chunked I/O (`64 KiB`–`256 KiB` buffers) and `asyncio.to_thread` / worker subprocesses for FFmpeg/Pillow so the event loop stays responsive and memory remains bounded.
- **Future Evolution:** Because storage, metadata, and gateway contracts are strictly separated behind `core/storage` and HTTP boundaries, high-throughput Rust data-plane sidecars (e.g., for S3/Range proxy or `TDENC2` bulk streaming) can later replace individual components without breaking APIs or schemas.
