# Storage Providers & Capability Matrix

STOWPOST enforces an explicit `ProviderCapabilities` contract across all backends. Unsupported operations fail closed (`501`/`422`) rather than simulating unsupported guarantees.

| Capability | Local Filesystem (`local`) | S3 / MinIO / R2 (`s3`, `r2`) | Optional Telegram (`telegram`) |
|---|---|---|---|
| `PutObject` / `GetObject` / `HeadObject` / `DeleteObject` | Yes | Yes | Yes (when authenticated) |
| `ReadRange` (`206 Partial Content`) | Yes (`64 KiB` streaming) | Yes (HTTP Range proxy) | No (stage to Local/S3 first) |
| `Initiate` / `UploadPart` / `Complete` / `AbortMultipartUpload` | Yes (atomic assembly) | Yes (S3 Multipart XML) | No (`TDMP1` manifest validation only) |
| `CopyObject` (server-side) | Yes | Yes (`x-amz-copy-source`) | No |
| `supports_public_serving` | Yes | Yes | **False by default** (`STOWPOST_TELEGRAM_PUBLIC_SERVING=false`) |
| `max_object_bytes` | Disk-bounded | 5 TiB | **2,000,000,000 bytes** |
| Rate-limit / cooldown behavior | N/A | HTTP backoff | Strict `FLOOD_WAIT` honoring; no account pooling |
| Encrypted format compatibility | Standard or TDENC2 | Standard or TDENC2 | `TDENC2` v2 + `TDMP1` v1 |
