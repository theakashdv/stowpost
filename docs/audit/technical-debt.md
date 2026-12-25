# Technical Debt Register

See also [migration-risks.md](migration-risks.md).

1. **IDOR / Tenant Scoping Hardening:** Audit every update/delete SQL statement (`sync_conflicts`, `deployments`, `sites`, `object_locations`) to enforce `workspace_id` checks at the database query boundary.
2. **Streaming File Hashing & Migration Staging:** Replace `.read_bytes()` in `core/synchronization/engine.py` (`_scan_local`) and `bytearray()` buffering in `core/storage/service.py` (`migrate_object_provider`) and `core/lifecycle/backup.py` with bounded `64 KiB` streaming temp-file pipelines so multi-GB objects remain memory-bounded.
3. **Empty Exception Catches:** Audit `core/lifecycle/gc.py` and `core/lifecycle/backup.py` and log structured warnings instead of silent `except Exception: pass`.
4. **Console Richness & Accessibility:** Expand `apps/console` with command palette (`Ctrl+K` / `Cmd+K`), object property inspector drawer, storage pools, DAM tags/collections, workflows, MCP/plugin status, and system diagnostics.
5. **CLI & SDK Parity:** Expand `apps/cli/main.py` `doctor` to inspect DB connectivity, migration ledger, storage permissions, disk space, worker queue depth, and provider health; add Node/TS SDK verification tests.
