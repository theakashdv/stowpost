# STOWPOST API Reference

Machine-readable OpenAPI 3.1 contract: `GET /v1/openapi.json` (interactive UI at `GET /v1/docs`).

## Authentication
- **Session cookie / Bearer token:** Obtained from `POST /v1/auth/setup` or `POST /v1/auth/login`.
- **Scoped API Key:** Generated via `POST /v1/auth/api-keys` and passed as `X-API-Key: sp_live_...`.

## Endpoint Groups
- `/v1/health`, `/v1/settings`, `/metrics`
- `/v1/auth/setup`, `/v1/auth/login`, `/v1/auth/logout`, `/v1/auth/me`, `/v1/auth/api-keys`
- `/v1/users`, `/v1/workspaces`, `/v1/projects`, `/v1/providers`, `/v1/providers/{id}/test`
- `/v1/buckets`, `/v1/objects`, `/v1/files`, `/v1/objects/{id}/download`, `/v1/objects/{id}/copy`, `/v1/objects/{id}/migrate`, `/v1/objects/{id}/signed-url`, `/v1/objects/{id}/restore`
- `/v1/uploads/multipart`, `/v1/temp`, `/v1/temp/gc`
- `/v1/images`, `/v1/videos`, `/v1/videos/{id}/process`, `/v1/audio`
- `/v1/shares`, `/s/{token}`
- `/v1/sites`, `/v1/sites/{id}/deployments`, `/v1/sites/{id}/rollback/{dep_id}`, `/v1/sites/{id}/domains`
- `/v1/sync/mappings`, `/v1/sync/mappings/{id}/run`, `/v1/sync/conflicts`
- `/v1/jobs`, `/v1/usage`, `/v1/backups`, `/v1/backups/restore-verify`, `/v1/activity`
- `/s3/{bucket}` & `/s3/{bucket}/{key}` (documented S3 subset)
- `/dav/{bucket}/{path}` (authenticated WebDAV)
- `/images/{id}`, `/videos/{id}`, `/videos/{id}/hls/{asset}`, `/videos/{id}/poster`, `/sites/{slug}/`
