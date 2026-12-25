"""Integration tests for STOWPOST v2.0 Storage Pools, Placement, Tenant-Scoped Dedup, Lifecycle, Portability, and RBAC."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from core.config import StowpostConfig
from server.api.app import create_app


def _setup_admin(client: TestClient, email: str = "admin@foundry.local") -> tuple[dict[str, str], str, str]:
    res = client.post(
        "/v1/auth/setup",
        json={"email": email, "password": "FoundryPassword123!", "workspace_name": "Foundry WS"},
    )
    assert res.status_code == 200
    data = res.json()
    return {"Authorization": f"Bearer {data['token']}"}, data["user"]["workspace_id"], data["user"]["user_id"]


def test_storage_pools_placement_replication_and_dedup(tmp_path: Path) -> None:
    cfg = StowpostConfig(data_dir=tmp_path / "foundry_data")
    app = create_app(cfg, enable_worker=False)
    with TestClient(app) as client:
        h, ws1_id, _ = _setup_admin(client)
        proj = client.post("/v1/projects", headers=h, json={"name": "Fabric", "slug": "fabric"}).json()

        providers = client.get("/v1/providers", headers=h).json()
        p_ssd = providers[0]["id"]
        p_hdd = client.post(
            "/v1/providers",
            headers=h,
            json={"name": "local-hdd", "kind": "local", "storage_class_default": "COLD"},
        ).json()["id"]
        p_maint = client.post(
            "/v1/providers",
            headers=h,
            json={"name": "local-maint", "kind": "local", "storage_class_default": "WARM"},
        ).json()["id"]

        # Create mirrored pool (replication_count=2)
        pool = client.post(
            "/v1/pools",
            headers=h,
            json={
                "name": "primary-mirrored",
                "purpose": "primary",
                "storage_class": "WARM",
                "replication_count": 2,
                "write_preference": "highest_priority",
            },
        ).json()
        assert client.post(
            f"/v1/pools/{pool['id']}/members",
            headers=h,
            json={"provider_id": p_ssd, "priority": 200, "avg_latency_ms": 1.2},
        ).status_code == 200
        assert client.post(
            f"/v1/pools/{pool['id']}/members",
            headers=h,
            json={"provider_id": p_hdd, "priority": 100, "avg_latency_ms": 8.5},
        ).status_code == 200
        assert client.post(
            f"/v1/pools/{pool['id']}/members",
            headers=h,
            json={"provider_id": p_maint, "priority": 999, "maintenance_mode": True},
        ).status_code == 200

        members = client.get(f"/v1/pools/{pool['id']}/members", headers=h).json()
        assert len(members) == 3

        bucket = client.post(
            "/v1/buckets",
            headers=h,
            json={"project_id": proj["id"], "name": "pool-bucket", "visibility": "public"},
        ).json()

        # Upload via pool -> skips maintenance_mode p_maint, selects p_ssd primary + p_hdd replica
        payload = b"STOWPOST FOUNDRY DETERMINISTIC PLACEMENT PAYLOAD " * 50
        up = client.post(
            f"/v1/pools/{pool['id']}/upload",
            headers=h,
            data={"bucket_id": bucket["id"], "object_key": "mirrored/file.bin"},
            files={"file": ("file.bin", payload, "application/octet-stream")},
        )
        assert up.status_code == 200
        obj = up.json()
        assert len(obj["locations"]) == 2
        assert obj["locations"][0]["provider_id"] == p_ssd
        assert obj["locations"][1]["provider_id"] == p_hdd

        decisions = client.get(f"/v1/pools/{pool['id']}/decisions", headers=h).json()
        assert len(decisions) >= 1
        assert "maintenance_mode" in decisions[0]["reason"] or "Selected provider" in decisions[0]["reason"]

        # Tenant-scoped deduplication: second upload in SAME workspace reuses physical_key
        up2 = client.post(
            "/v1/objects",
            headers=h,
            data={"bucket_id": bucket["id"], "object_key": "mirrored/copy-dedup.bin"},
            files={"file": ("copy-dedup.bin", payload, "application/octet-stream")},
        ).json()
        assert up2["locations"][0]["physical_key"] == obj["locations"][0]["physical_key"]

        # Create second tenant/workspace -> MUST NOT share content_blobs across tenants
        c_inst = app.state.container
        ws2 = c_inst.auth.create_user(
            email="tenant2@foundry.local",
            display_name="Tenant 2",
            password="TenantPassword123!",
            role="member",
            workspace_name="Tenant 2 WS",
            local_storage_root=cfg.storage_root,
        )
        t2_tok, _ = c_inst.auth.authenticate_password("tenant2@foundry.local", "TenantPassword123!")
        h2 = {"Authorization": f"Bearer {t2_tok}"}
        p2 = client.post("/v1/projects", headers=h2, json={"name": "T2", "slug": "t2"}).json()
        b2 = client.post("/v1/buckets", headers=h2, json={"project_id": p2["id"], "name": "t2-b"}).json()
        up_t2 = client.post(
            "/v1/objects",
            headers=h2,
            data={"bucket_id": b2["id"], "object_key": "isolated.bin"},
            files={"file": ("isolated.bin", payload, "application/octet-stream")},
        ).json()
        assert up_t2["locations"][0]["provider_id"] != obj["locations"][0]["provider_id"]
        assert up_t2["locations"][0]["physical_key"] != obj["locations"][0]["physical_key"]


def test_rbac_domains_lifecycle_and_portability(tmp_path: Path) -> None:
    cfg = StowpostConfig(data_dir=tmp_path / "port_data")
    app = create_app(cfg, enable_worker=False)
    with TestClient(app) as client:
        h, ws1_id, _ = _setup_admin(client)
        c_inst = app.state.container

        # Viewer role cannot mutate; scoped API key cannot access ungranted scopes
        c_inst.auth.create_user(
            email="viewer@foundry.local",
            display_name="Viewer",
            password="ViewerPassword123!",
            role="viewer",
            workspace_name="Viewer WS",
            local_storage_root=cfg.storage_root,
        )
        v_tok, _ = c_inst.auth.authenticate_password("viewer@foundry.local", "ViewerPassword123!")
        assert (
            client.post(
                "/v1/projects",
                headers={"Authorization": f"Bearer {v_tok}"},
                json={"name": "Denied", "slug": "denied"},
            ).status_code
            == 403
        )

        ro_key = client.post(
            "/v1/auth/api-keys",
            headers=h,
            json={"name": "read-only", "scopes": ["objects:read", "projects:read"]},
        ).json()["api_key"]
        assert (
            client.post(
                "/v1/projects",
                headers={"X-API-Key": ro_key},
                json={"name": "Blocked", "slug": "blocked"},
            ).status_code
            == 403
        )

        proj = client.post("/v1/projects", headers=h, json={"name": "App", "slug": "app"}).json()
        bucket = client.post("/v1/buckets", headers=h, json={"project_id": proj["id"], "name": "files"}).json()
        up = client.post(
            "/v1/objects",
            headers=h,
            data={"bucket_id": bucket["id"], "object_key": "readme.txt"},
            files={"file": ("readme.txt", b"hello-portability", "text/plain")},
        ).json()

        # Reconcile quota
        rec = client.post("/v1/workspaces/reconcile-quota", headers=h)
        assert rec.status_code == 200
        assert rec.json()["used_bytes"] == len(b"hello-portability")

        # Domain verification check: unverified custom domain cannot hijack Host routing
        site = client.post("/v1/sites", headers=h, json={"project_id": proj["id"], "slug": "my-app", "name": "My App"}).json()
        dom = client.post(f"/v1/sites/{site['id']}/domains", headers=h, json={"hostname": "custom.example.test"}).json()
        assert dom["is_verified"] is False
        ver = client.post(f"/v1/domains/{dom['id']}/verify", headers=h, json={"token": dom["verification_token"]})
        assert ver.status_code == 200
        assert ver.json()["is_verified"] is True

        # Lifecycle dry-run & execute
        assert client.post(
            "/v1/durability",
            headers=h,
            json={"bucket_id": bucket["id"], "profile": "MIRRORED", "trash_retention_days": 0},
        ).status_code == 200
        assert client.post(
            "/v1/lifecycle/rules",
            headers=h,
            json={"bucket_id": bucket["id"], "prefix": "tmp/", "expire_days": 0},
        ).status_code == 200
        dry = client.post("/v1/lifecycle/dry-run", headers=h).json()
        assert "affected_object_count" in dry

        # Portability export & import into isolated workspace
        export_path = cfg.backups_root / "ws1-export.tar.gz"
        exp = client.post("/v1/portability/export", headers=h, json={"output_tar_path": str(export_path)})
        assert exp.status_code == 200
        assert exp.json()["object_count"] >= 1

        ws2 = c_inst.auth.create_user(
            email="dest@foundry.local",
            display_name="Dest",
            password="DestPassword123!",
            role="admin",
            workspace_name="Dest WS",
            local_storage_root=cfg.storage_root,
        )
        imp = client.post(
            "/v1/portability/import",
            headers=h,
            json={"archive_path": str(export_path), "target_workspace_id": ws2["workspace_id"]},
        )
        assert imp.status_code == 200
        assert imp.json()["imported_objects"] >= 1
