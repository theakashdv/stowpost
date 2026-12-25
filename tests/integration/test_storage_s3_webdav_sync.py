"""Integration tests for S3 compatibility, WebDAV, 3-tree sync, provider migration, Unicode, and zip-slip security."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from core.config import StowpostConfig
from core.synchronization.engine import TreeEntry, plan_three_way_sync
from server.api.app import create_app


def _auth_headers(client: TestClient) -> tuple[dict[str, str], str]:
    res = client.post(
        "/v1/auth/setup",
        json={"email": "ops@stowpost.local", "password": "SecurePassword123!"},
    )
    token = res.json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    proj = client.post("/v1/projects", headers=h, json={"name": "Core", "slug": "core"}).json()
    return h, proj["id"]


def test_s3_subset_and_multipart_and_unicode(tmp_path: Path) -> None:
    app = create_app(StowpostConfig(data_dir=tmp_path / "s3_data"), enable_worker=False)
    with TestClient(app) as client:
        h, _ = _auth_headers(client)

        assert client.put("/s3/assets-bucket", headers=h).status_code == 200
        # Zero-byte & Unicode / Tamil filename
        assert client.put("/s3/assets-bucket/empty.bin", headers=h, content=b"").status_code == 200
        tamil_key = "docs/தமிழ் ஆவணம் 2026.txt"
        tamil_data = "வணக்கம் STOWPOST".encode("utf-8")
        assert client.put(f"/s3/assets-bucket/{tamil_key}", headers=h, content=tamil_data).status_code == 200

        listed = client.get("/s3/assets-bucket?prefix=docs/", headers=h)
        assert listed.status_code == 200
        assert "2026.txt" in listed.text

        fetched = client.get(f"/s3/assets-bucket/{tamil_key}", headers=h)
        assert fetched.status_code == 200
        assert fetched.content == tamil_data

        # S3 CopyObject (URL-encoded copy-source header per S3/HTTP spec)
        from urllib.parse import quote

        cp = client.put(
            "/s3/assets-bucket/docs/copy.txt",
            headers={**h, "x-amz-copy-source": quote(f"/assets-bucket/{tamil_key}", safe="/")},
        )
        assert cp.status_code == 200
        assert client.get("/s3/assets-bucket/docs/copy.txt", headers=h).content == tamil_data

        # S3 Multipart upload
        init = client.post("/s3/assets-bucket/big/assembled.bin?uploads", headers=h)
        assert init.status_code == 200
        upload_id = init.text.split("<UploadId>")[1].split("</UploadId>")[0]
        p1 = client.put(f"/s3/assets-bucket/big/assembled.bin?partNumber=1&uploadId={upload_id}", headers=h, content=b"HELLO-")
        p2 = client.put(f"/s3/assets-bucket/big/assembled.bin?partNumber=2&uploadId={upload_id}", headers=h, content=b"STOWPOST")
        etag1 = p1.headers["etag"]
        etag2 = p2.headers["etag"]
        comp = client.post(
            f"/s3/assets-bucket/big/assembled.bin?uploadId={upload_id}",
            headers=h,
            content=f"<CompleteMultipartUpload><Part><PartNumber>1</PartNumber><ETag>{etag1}</ETag></Part><Part><PartNumber>2</PartNumber><ETag>{etag2}</ETag></Part></CompleteMultipartUpload>",
        )
        assert comp.status_code == 200
        assert client.get("/s3/assets-bucket/big/assembled.bin", headers=h).content == b"HELLO-STOWPOST"


def test_webdav_and_provider_migration_and_zip_slip(tmp_path: Path) -> None:
    app = create_app(StowpostConfig(data_dir=tmp_path / "dav_data"), enable_worker=False)
    with TestClient(app) as client:
        h, proj_id = _auth_headers(client)
        bucket = client.post("/v1/buckets", headers=h, json={"project_id": proj_id, "name": "dav-bucket"}).json()

        # WebDAV lifecycle
        assert client.request("OPTIONS", "/dav/dav-bucket", headers=h).status_code == 200
        assert client.put("/dav/dav-bucket/notes/todo.txt", headers=h, content=b"ship-stowpost").status_code == 201
        prop = client.request("PROPFIND", "/dav/dav-bucket", headers=h)
        assert prop.status_code == 207
        assert "notes/todo.txt" in prop.text
        assert client.get("/dav/dav-bucket/notes/todo.txt", headers=h).content == b"ship-stowpost"

        # Add second local provider and migrate object without changing ID
        p2 = client.post(
            "/v1/providers",
            headers=h,
            json={"name": "local-cold", "kind": "local", "storage_class_default": "COLD"},
        ).json()
        obj_id = client.get(f"/v1/objects?bucket_id={bucket['id']}", headers=h).json()["items"][0]["id"]
        migrated = client.post(
            f"/v1/objects/{obj_id}/migrate",
            headers=h,
            json={"target_provider_id": p2["id"], "keep_source": False},
        )
        assert migrated.status_code == 200
        assert migrated.json()["id"] == obj_id
        assert migrated.json()["locations"][0]["provider_id"] == p2["id"]
        assert client.get(f"/v1/objects/{obj_id}/download", headers=h).content == b"ship-stowpost"

        # Zip-slip traversal must be rejected
        site = client.post("/v1/sites", headers=h, json={"project_id": proj_id, "slug": "sec-site", "name": "Sec"}).json()
        bad_zip = io.BytesIO()
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../../evil.txt", b"pwn")
        resp = client.post(
            f"/v1/sites/{site['id']}/deployments",
            headers=h,
            files={"file": ("bad.zip", bad_zip.getvalue(), "application/zip")},
        )
        assert resp.status_code == 400


def test_sync_engine_conflicts_and_mass_deletion_guard(tmp_path: Path) -> None:
    # 1. Pure planner guard checks
    synced = {
        "a.txt": TreeEntry("a.txt", "111", 3),
        "b.txt": TreeEntry("b.txt", "222", 3),
        "c.txt": TreeEntry("c.txt", "333", 3),
    }
    # Remote offline must abort without deleting anything
    _, aborted_offline, _ = plan_three_way_sync(
        local_tree=synced, remote_tree={}, synced_tree=synced, remote_available=False
    )
    assert aborted_offline is True

    # Deleting 2 out of 3 synced files (>50% and >=2) triggers mass-deletion guard
    _, aborted_mass, _ = plan_three_way_sync(
        local_tree={"c.txt": synced["c.txt"]}, remote_tree=synced, synced_tree=synced, remote_available=True
    )
    assert aborted_mass is True

    # 2. Live SyncEngine upload + download + conflict resolution
    app = create_app(StowpostConfig(data_dir=tmp_path / "sync_data"), enable_worker=False)
    with TestClient(app) as client:
        h, proj_id = _auth_headers(client)
        bucket = client.post("/v1/buckets", headers=h, json={"project_id": proj_id, "name": "sync-bucket"}).json()
        sync_dir = tmp_path / "local_folder"
        sync_dir.mkdir()
        (sync_dir / "hello.txt").write_text("v1-local", encoding="utf-8")

        mapping = client.post(
            "/v1/sync/mappings",
            headers=h,
            json={"bucket_id": bucket["id"], "local_path": str(sync_dir)},
        ).json()
        run1 = client.post(f"/v1/sync/mappings/{mapping['id']}/run", headers=h).json()
        assert run1["aborted"] is False
        assert run1["applied"] == [{"action": "upload", "path": "hello.txt"}]

        # Modify both sides -> explicit conflict
        (sync_dir / "hello.txt").write_text("v2-local", encoding="utf-8")
        client.post(
            "/v1/objects",
            headers=h,
            data={"bucket_id": bucket["id"], "object_key": "hello.txt"},
            files={"file": ("hello.txt", b"v2-remote", "text/plain")},
        )
        run2 = client.post(f"/v1/sync/mappings/{mapping['id']}/run", headers=h).json()
        assert run2["conflicts"] == 1
        conflicts = client.get("/v1/sync/conflicts", headers=h).json()
        assert len(conflicts) == 1
        res = client.post(
            f"/v1/sync/conflicts/{conflicts[0]['id']}/resolve",
            headers=h,
            json={"resolution": "keep_both"},
        )
        assert res.status_code == 200
