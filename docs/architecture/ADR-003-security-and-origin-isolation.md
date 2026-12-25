# ADR-003: Security Boundaries, Origin Isolation & Auth Model

- **Status:** Accepted
- **Date:** 2026-12-25
- **Owner:** Application Security Engineer & IAM Engineer

## Trust Boundaries

1. **Management API (`/v1/*`) & Console:** Authenticated via Argon2id user passwords + HMAC-SHA256 session tokens (`HttpOnly`, `SameSite=Lax`) or scoped SHA-256-hashed API keys (`sp_live_<prefix>_<secret>`).
2. **Hosted User Websites (`server/gateway` / `*.sites.<base_domain>` or `/sites-preview/<site_slug>/`):**
   - Production deployments serve user websites on isolated subdomains (`https://<project>.sites.example.org`) via Caddy/Nginx so user JS cannot access management cookies or `localStorage` on the console origin.
   - Local single-host fallback serves `/sites/<slug>/` with strict `Content-Security-Policy` sandbox headers when separate subdomains are not configured, and never leaks server environment variables or API credentials.
3. **Storage Providers & Credentials:**
   - Provider secrets (S3 secret keys, Telegram `api_hash` / session strings) are encrypted at rest using an administrator-configured master key (`STOWPOST_MASTER_KEY` via Fernet/AES-GCM/HKDF) or local auto-generated secret file (`0600`), never logged, and never returned in API responses (`redacted` in `GET /v1/providers`).
4. **Input & Media Hardening:**
   - Path normalization rejects `..`, NUL bytes, control chars, and Windows reserved paths.
   - ZIP extraction (`deployments`, archive inspection) checks every member's normalized relative path, rejects symlinks, enforces total extracted size & file count limits, and prevents zip-slip and zip-bomb exhaustion.
   - SVG delivery forces `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'` and `X-Content-Type-Options: nosniff` (or attachment download when unsafe).
   - Image transformations enforce strict caps on requested width/height (`<= 4096px`), decoded source pixels (`<= 64 MP`), and processing timeouts.
   - Remote URL imports (if enabled) validate scheme (`http`/`https`) and block loopback/link-local/private RFC1918 CIDR ranges (SSRF guard).
