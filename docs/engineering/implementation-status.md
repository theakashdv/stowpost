# STOWPOST v2.0 (FOUNDRY) Implementation Status

| Milestone | Scope | Status | Evidence |
|---|---|---|---|
| Milestone 01 | Audit, source verification, licensing, baseline tests, audit docs | **COMPLETED** | `docs/audit/*`, `v1.0.0` baseline `8/8` pytest + console build |
| Milestone 02 | Repair v1 defects (security/RBAC/domains/streaming/GC/indexes) | **COMPLETED** | `server/api/deps.py`, `v1_routes.py`, `core/*`, `migrations/002_foundry_v2.sql` |
| Milestone 03–05 | Storage pools, deterministic placement, replication, tenant-scoped dedup, durability, quota reconciliation, lifecycle dry-run/execute | **COMPLETED** | `core/storage/pools.py`, `core/lifecycle/policies.py`, `server/api/v2_storage_routes.py`, `test_storage_pools_placement_replication_and_dedup` |
| Milestone 06–07 | Operator search (`mime:`, `ext:`, `class:`, `sha:`, `type:`, `tag:`, `is:duplicate`), DAM (collections, tags, saved searches, streaming ZIP batch export), Media `/i/` presets | **COMPLETED** | `core/dam/service.py`, `core/search/service.py`, `core/media/images.py`, `test_dam_search_operators_workflows_plugins_and_mcp` |
| Milestone 08–10 | Declarative YAML workflows (SSRF PIN + loop guard), Open-Source Plugin loader + `reference_webhook`, MCP server (20 tools stdio + `/v1/mcp`) | **COMPLETED** | `core/automation/engine.py`, `plugins/loader.py`, `plugins/reference_webhook/`, `server/mcp/server.py`, `test_dam_search_operators_workflows_plugins_and_mcp` |
| Milestone 11–12 | Workspace portability export/import (SHA-256 + secret stripping), `stowpost doctor`, CLI/SDK v2, `@stowpost/console@2.0.0` | **COMPLETED** | `core/portability/exporter.py`, `apps/cli/main.py`, `apps/console/`, `test_rbac_domains_lifecycle_and_portability` |
| Milestone 14–15 | ECC security audit remediation, additive indexes (`003_v2_security_indexes.sql`), `11/11` pytest, benchmark, v2.0.0 release prep | **COMPLETED** | `docs/engineering/test-evidence.md`, `docs/FINAL_ACCEPTANCE_REPORT.md` |
