# Security Policy & Trust Boundaries

## Trust Boundaries
- **Management Console & `/v1` API:** Authenticated with Argon2id passwords, `HttpOnly` session cookies, or SHA-256-hashed scoped API keys (`X-API-Key`).
- **Static Websites (`/sites/{slug}` or `*.sites.<base_domain>`):** Production deployments isolate sites onto separate subdomains via Caddy/Nginx so user scripts cannot read management session cookies.
- **Provider Credentials:** S3 secrets and optional Telegram `api_hash` / session strings are sealed at rest with `STOWPOST_MASTER_KEY` (Fernet AEAD) and never returned in API responses or logs.

## Input & Extraction Protections
- Object keys and sync paths reject `..`, NUL bytes, and symlink escapes.
- Site ZIP deployments reject symlinks, `..` zip-slip paths, and enforce configurable archive/file limits (`STOWPOST_MAX_SITE_ZIP_BYTES`, `STOWPOST_MAX_SITE_FILES`).
- Image transformations enforce `STOWPOST_MAX_IMAGE_DIMENSION` (`4096`) and `STOWPOST_MAX_IMAGE_PIXELS` (`64,000,000`).
- SVG images are served with `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'` and `X-Content-Type-Options: nosniff`.
