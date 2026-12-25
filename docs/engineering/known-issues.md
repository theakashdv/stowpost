# Known Issues Register

- **Host tooling constraints (local Windows 11 environment):** `docker` CLI and `cargo`/`rustc` are absent on this host; Docker Compose/K8s runtime tests and upstream `Telegram-Drive/` Rust unit/E2E suites remain `BLOCKED` locally until executed on Docker/Rust-equipped runners.
- **External live providers & browsers:** Live external S3/MinIO, PostgreSQL/Valkey, authorized live Telegram MTProto accounts, and Playwright multi-browser (`Chromium`/`Firefox`/`WebKit`) UI suites are `NOT RUN` locally due to absent external credentials/containers.
- **Upstream isolation:** `Telegram-Drive/` and its legacy supporter documentation remain intentionally untouched and strictly isolated from STOWPOST functionality.
- **Deferred dynamic hosting runtime (Section 12):** Arbitrary container-based application hosting remains `NOT IMPLEMENTED` and disabled behind isolation boundaries.
