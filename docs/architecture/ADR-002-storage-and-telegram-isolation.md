# ADR-002: Storage Abstraction, Storage Classes & Telegram Isolation

- **Status:** Accepted
- **Date:** 2026-12-25
- **Owner:** Storage Infrastructure Engineer & Telegram MTProto Integration Engineer

## Context

STOWPOST must unify multiple heterogeneous backends—Local Filesystem, S3-compatible object storage (MinIO/R2/AWS), WebDAV, and optional Telegram—without pretending every provider supports identical semantics.

Upstream `Telegram-Drive` exposes Telegram-specific constraints:
- Maximum single object size: `2,000,000,000` bytes (less for `TDENC2` envelope overhead).
- `TDMP1` multi-part objects (`<= 1.9 GB` slices, max `128` parts) with manifest-last publication and manifest-first deletion.
- Strict rate limits (`FLOOD_WAIT`), no arbitrary random-write or server-side copy across arbitrary non-owned peers, and non-public-CDN terms.

## Decision

1. **Explicit Capability Matrix (`ProviderCapabilities`):** Every storage provider declares boolean/numeric capabilities:
   - `supports_range_read`
   - `supports_multipart_upload`
   - `supports_server_copy`
   - `supports_public_serving`
   - `supports_versioning`
   - `max_object_bytes` (e.g., `None` for local/S3, `2_000_000_000` for Telegram single-object)
   Unsupported operations return explicit `UnsupportedProviderOperationError` (HTTP `501` / `422`) rather than faking support.
2. **Logical vs. Physical Separation:**
   - `objects` + `object_versions` store logical identity (`id`, `bucket_id`, `key`, `version_id`, `size_bytes`, `mime_type`, `sha256`, `storage_class`, `expires_at`, `availability_state`).
   - `object_locations` tracks physical replicas (`provider_id`, `physical_key`, `replica_role`, `status`, `verified_at`), enabling multiple replicas per logical object and zero-ID-change migration across providers.
3. **Storage Classes & Policy Routing:**
   - `HOT`, `WARM`, `COLD`, `TEMP`, `PRIVATE`, `BACKUP` policies map to administrator-configured provider pools.
4. **Telegram Isolation Rules:**
   - Telegram is strictly **optional** and **disabled by default** for public web serving (`allow_public_serving = False` unless explicitly overridden after terms review).
   - Never use Telegram as a live database, session store, cache, or compute runtime.
   - Public URLs (`/v1/...`, `/images/...`, `/videos/...`, site assets) expose only opaque STOWPOST identifiers—never Telegram channel IDs, `api_hash`, session files, or local file paths.
   - Account rotation/pooling to evade Telegram rate limits is prohibited; bounded exponential backoff honoring `FLOOD_WAIT` is enforced.

## Consequences

- Public assets on `local` or `s3` remain 100% available even if Telegram disconnects, expires, or is disabled.
- Provider migrations update `object_locations` and verify SHA-256 integrity before pruning old replicas, preventing silent data loss.
