# Next Actions (Post-v2.0.0 Release)

1. Run `docker compose up -d --build` in CI or on a Docker-enabled Linux host to verify PostgreSQL + Valkey + Caddy Mode B/C stack.
2. Execute Playwright cross-browser & axe-core accessibility verification against the built `@stowpost/console@2.0.0` bundle.
3. Run external live-provider integration tests against MinIO/S3, Cloudflare R2, and an authorized Telegram MTProto account.
4. Run 100,000-object scale and k6 concurrency benchmarks against PostgreSQL + Valkey.
