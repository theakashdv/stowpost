"""Executable verification for STOWPOST 72-phase foundation (P04-P12) & resumable/delivery demo (P27-P29)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from core.config import StowpostConfig
from core.storage.base import VersionConflictError
from server.api.app import create_app
from server.workers.runner import JobWorker


def _b64(val: str) -> str:
    return base64.b64encode(val.encode("utf-8")).decode("ascii")


def _sample_png_with_padding(target_bytes: int = 262144) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (512, 512), (29, 78, 216))
    img.save(buf, format="PNG")
    raw = buf.getvalue()
    if len(raw) < target_bytes:
        # PNG comment/trailing padding safely preserves valid decoded image dimensions
        raw = raw + (b"\x00STOWPOST_PAD" * ((target_bytes - len(raw)) // 13 + 1))
    return raw


def test_p04_startup_and_p05_p11_worker_lease_recovery(tmp_path: Path) -> None:
    data_1 = tmp_path / "node_1"
    data_2 = tmp_path / "node_2"

    # P04: First startup seeds admin + object; restart preserves both; separate empty root stays independent
    app1 = create_app(StowpostConfig(data_dir=data_1), enable_worker=False)
    with TestClient(app1) as client1:
        assert client1.get("/v1/health").json()["needs_setup"] is True
        setup = client1.post(
            "/v1/auth/setup",
            json={"email": "admin1@stowpost.local", "password": "Admin1Password!"},
        ).json()
        h1 = {"Authorization": f"Bearer {setup['token']}"}
        proj = client1.post("/v1/projects", headers=h1, json={"name": "P04", "slug": "p04"}).json()
        bkt = client1.post("/v1/buckets", headers=h1, json={"project_id": proj["id"], "name": "core"}).json()
        up = client1.post(
            "/v1/objects",
            headers=h1,
            data={"bucket_id": bkt["id"], "object_key": "persist.txt"},
            files={"file": ("persist.txt", b"survives-restart", "text/plain")},
        ).json()
        ws_id = setup["user"]["workspace_id"]

    app1_restarted = create_app(StowpostConfig(data_dir=data_1), enable_worker=False)
    with TestClient(app1_restarted) as client1b:
        assert client1b.get("/v1/health").json()["needs_setup"] is False
        login = client1b.post(
            "/v1/auth/login",
            json={"email": "admin1@stowpost.local", "password": "Admin1Password!"},
        ).json()
        h1b = {"Authorization": f"Bearer {login['token']}"}
        dl = client1b.get(f"/v1/objects/{up['id']}/download", headers=h1b)
        assert dl.status_code == 200
        assert dl.content == b"survives-restart"

    app2 = create_app(StowpostConfig(data_dir=data_2), enable_worker=False)
    with TestClient(app2) as client2:
        assert client2.get("/v1/health").json()["needs_setup"] is True

    # P05 & P11: Two JobWorker claimants, unexpired lease isolation, crash expiry recovery, idempotency & DLQ replay
    cfg = StowpostConfig(data_dir=data_1)
    container = create_app(cfg, enable_worker=False).state.container
    try:
        w1 = JobWorker(
            cfg, container.db, container.storage, container.video, container.gc, container.backups,
            worker_id="claimant-w1", lease_seconds=60,
        )
        w2 = JobWorker(
            cfg, container.db, container.storage, container.video, container.gc, container.backups,
            worker_id="claimant-w2", lease_seconds=60,
        )
        idem = f"verify:{ws_id}:{up['id']}:{up['current_version_id']}"
        jid1 = w1.enqueue(ws_id, "verify_object", {"object_id": up["id"]}, idempotency_key=idem)
        jid2 = w1.enqueue(ws_id, "verify_object", {"object_id": up["id"]}, idempotency_key=idem)
        assert jid1 == jid2  # Idempotent deduplication

        # w1 claims job cleanly; starting/polling w2 must NOT steal active unexpired lease
        claimed = w1.claim_next_job()
        assert claimed is not None and claimed["id"] == jid1 and claimed["worker_id"] == "claimant-w1"
        assert w2.recover_interrupted_jobs() == 0
        assert w2.claim_next_job() is None

        # Simulate w1 stopping abruptly after lease expires
        past = (datetime.now(timezone.utc) - timedelta(seconds=120)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        with container.db.transaction() as conn:
            conn.execute("UPDATE processing_jobs SET lease_expires_at = ? WHERE id = ?", (past, jid1))

        assert asyncio.run(w2.process_one()) is True
        with container.db.read() as conn:
            done_row = conn.execute("SELECT status, worker_id, lease_expires_at, result_json FROM processing_jobs WHERE id = ?", (jid1,)).fetchone()
        assert done_row["status"] == "completed"
        assert done_row["worker_id"] is None and done_row["lease_expires_at"] is None
        assert json.loads(done_row["result_json"])["verified"] is True

        # Dead-letter replay and cancel check
        bad_id = w1.enqueue(ws_id, "nonexistent_op", {}, max_attempts=1)
        assert asyncio.run(w1.process_one()) is True
        with container.db.read() as conn:
            assert conn.execute("SELECT status FROM processing_jobs WHERE id = ?", (bad_id,)).fetchone()["status"] == "dead_letter"
        replayed = w1.replay_dead_letter(ws_id, bad_id)
        assert replayed["status"] == "queued"
        cancelled = w1.cancel_job(ws_id, bad_id)
        assert cancelled["status"] == "cancelled"
    finally:
        container.close()


def test_p27_p28_p29_interrupted_37pct_resume_delivery_and_restore(tmp_path: Path) -> None:
    data_dir = tmp_path / "demo_node"
    payload = _sample_png_with_padding(262144)
    total_len = len(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()
    split_37 = int(total_len * 0.37)

    # Second local provider directory for P09/P20 migration test
    alt_provider_root = (tmp_path / "alt_local_store").resolve()
    alt_provider_root.mkdir(parents=True, exist_ok=True)

    app = create_app(StowpostConfig(data_dir=data_dir), enable_worker=False)
    with TestClient(app) as client:
        setup = client.post(
            "/v1/auth/setup",
            json={"email": "owner@stowpost.local", "password": "OwnerPassword123!"},
        ).json()
        ws1_id = setup["user"]["workspace_id"]
        h_owner = {"Authorization": f"Bearer {setup['token']}"}

        # Create second user in the SAME workspace to test P28 upload ownership isolation
        c_inst = app.state.container
        u2_setup = c_inst.auth.create_user(
            email="peer@stowpost.local",
            display_name="Peer Writer",
            password="PeerPassword123!",
            role="member",
            workspace_id=ws1_id,
        )
        u2_login = client.post(
            "/v1/auth/login",
            json={"email": "peer@stowpost.local", "password": "PeerPassword123!"},
        ).json()
        h_peer = {"Authorization": f"Bearer {u2_login['token']}"}

        # Tight quota: allows exactly 1 copy + a small margin (< 2 copies) to catch any double quota charge
        c_inst.db.connect()
        with c_inst.db.transaction() as conn:
            conn.execute("UPDATE workspaces SET quota_bytes = ? WHERE id = ?", (total_len + 4096, ws1_id))

        proj = client.post("/v1/projects", headers=h_owner, json={"name": "Demo", "slug": "demo"}).json()
        bucket = client.post(
            "/v1/buckets",
            headers=h_owner,
            json={"project_id": proj["id"], "name": "assets", "visibility": "public"},
        ).json()

        alt_prov = client.post(
            "/v1/providers",
            headers=h_owner,
            json={"name": "secondary-disk", "kind": "local", "config": {"root_dir": str(alt_provider_root)}},
        ).json()

        # TUS upload creation reserves quota BEFORE bytes arrive
        create_res = client.post(
            "/v1/tus",
            headers={
                **h_owner,
                "Tus-Resumable": "1.0.0",
                "Upload-Length": str(total_len),
                "Upload-Metadata": f"bucket_id {_b64(bucket['id'])},object_key {_b64('shots/hero.png')},mime_type {_b64('image/png')}",
            },
        )
        assert create_res.status_code == 201
        tus_location = create_res.headers["location"]

        # Quota reservation blocks a second concurrent upload that would exceed quota
        over_quota = client.post(
            "/v1/tus",
            headers={
                **h_owner,
                "Tus-Resumable": "1.0.0",
                "Upload-Length": str(total_len),
                "Upload-Metadata": f"bucket_id {_b64(bucket['id'])},object_key {_b64('shots/second.png')}",
            },
        )
        assert over_quota.status_code == 400

        # Upload first 37%, then disconnect/close TestClient!
        p1 = client.patch(
            tus_location,
            headers={
                **h_owner,
                "Tus-Resumable": "1.0.0",
                "Upload-Offset": "0",
                "Content-Type": "application/offset+octet-stream",
            },
            content=payload[:split_37],
        )
        assert p1.status_code == 204
        assert int(p1.headers["upload-offset"]) == split_37

        # Peer user in same workspace CANNOT inspect or resume owner's TUS upload
        assert client.head(tus_location, headers={**h_peer, "Tus-Resumable": "1.0.0"}).status_code == 403
        assert (
            client.patch(
                tus_location,
                headers={
                    **h_peer,
                    "Tus-Resumable": "1.0.0",
                    "Upload-Offset": str(split_37),
                    "Content-Type": "application/offset+octet-stream",
                },
                content=payload[split_37:],
            ).status_code
            == 403
        )

    # Restart app on same data_dir (simulates tab close + worker/server restart)
    app_resumed = create_app(StowpostConfig(data_dir=data_dir), enable_worker=False)
    with TestClient(app_resumed) as client2:
        login2 = client2.post(
            "/v1/auth/login",
            json={"email": "owner@stowpost.local", "password": "OwnerPassword123!"},
        ).json()
        h2 = {"Authorization": f"Bearer {login2['token']}"}

        # Discover durable offset via HEAD
        head_res = client2.head(tus_location, headers={**h2, "Tus-Resumable": "1.0.0"})
        assert head_res.status_code == 200
        assert int(head_res.headers["upload-offset"]) == split_37

        # Stale offset replay returns 409 with actual server offset
        stale = client2.patch(
            tus_location,
            headers={
                **h2,
                "Tus-Resumable": "1.0.0",
                "Upload-Offset": "0",
                "Content-Type": "application/offset+octet-stream",
            },
            content=payload[:128],
        )
        assert stale.status_code == 409
        assert int(stale.headers["upload-offset"]) == split_37

        # Resume remaining 63% to completion
        p2 = client2.patch(
            tus_location,
            headers={
                **h2,
                "Tus-Resumable": "1.0.0",
                "Upload-Offset": str(split_37),
                "Content-Type": "application/offset+octet-stream",
            },
            content=payload[split_37:],
        )
        assert p2.status_code == 204
        assert int(p2.headers["upload-offset"]) == total_len
        assert p2.headers["x-stowpost-upload-status"] == "completed"
        obj_id = p2.headers["x-stowpost-object-id"]

        # Replay final completion PATCH -> idempotent (returns same object_id, 1 quota charge)
        replay = client2.patch(
            tus_location,
            headers={
                **h2,
                "Tus-Resumable": "1.0.0",
                "Upload-Offset": str(total_len),
                "Content-Type": "application/offset+octet-stream",
            },
            content=b"",
        )
        assert replay.status_code == 204
        assert replay.headers["x-stowpost-object-id"] == obj_id

        # Check 1 object, 1 quota charge, valid SHA-256 checksum
        usage = client2.get("/v1/usage", headers=h2).json()
        assert usage["object_count"] == 1
        assert usage["stored_bytes"] == total_len
        assert usage["used_bytes"] == total_len
        meta = client2.get(f"/v1/objects/{obj_id}", headers=h2).json()
        assert meta["sha256"] == expected_sha

        # Run worker verify_object job spawned by Tus finalization
        assert asyncio.run(app_resumed.state.container.worker.process_one()) is True

        # P29 Delivery: HEAD, 206 Range, 416 Out-of-Range, 304 Weak/Multi-ETag, If-Range fallback, Share revocation
        head_dl = client2.head(f"/v1/objects/{obj_id}/download", headers=h2)
        assert head_dl.status_code == 200
        assert head_dl.headers["accept-ranges"] == "bytes"
        etag = head_dl.headers["etag"]

        r206 = client2.get(f"/v1/objects/{obj_id}/download", headers={**h2, "Range": "bytes=0-127"})
        assert r206.status_code == 206
        assert r206.content == payload[:128]
        assert r206.headers["content-range"] == f"bytes 0-127/{total_len}"

        assert client2.get(f"/v1/objects/{obj_id}/download", headers={**h2, "Range": f"bytes={total_len + 500}-"}).status_code == 416
        assert client2.get(f"/v1/objects/{obj_id}/download", headers={**h2, "If-None-Match": f'"other", W/{etag}'}).status_code == 304

        if_range_miss = client2.get(
            f"/v1/objects/{obj_id}/download",
            headers={**h2, "Range": "bytes=0-63", "If-Range": '"stale-etag-mismatch"'},
        )
        assert if_range_miss.status_code == 200
        assert len(if_range_miss.content) == total_len

        # Share link HEAD/Range + immediate revocation
        share = client2.post("/v1/shares", headers=h2, json={"object_id": obj_id, "max_downloads": 1}).json()
        assert client2.head(share["url"]).status_code == 200
        s206 = client2.get(share["url"], headers={"Range": "bytes=0-31"})
        assert s206.status_code == 206 and s206.content == payload[:32]
        assert client2.delete(f"/v1/shares/{share['id']}", headers=h2).status_code == 200
        assert client2.get(share["url"]).status_code == 404

        # Publish image derivative + migrate original between providers keeping stable public ID
        deriv = client2.get(f"/images/{obj_id}?w=120&format=webp")
        assert deriv.status_code == 200 and deriv.headers["content-type"] == "image/webp"

        mig = client2.post(
            f"/v1/objects/{obj_id}/migrate",
            headers=h2,
            json={"target_provider_id": alt_prov["id"], "keep_source": False},
        )
        assert mig.status_code == 200
        assert client2.get(f"/v1/objects/{obj_id}/download", headers=h2).content == payload

        # P10 Version Conflict check (optimistic expected_version_id)
        try:
            asyncio.run(
                app_resumed.state.container.storage.put_object(
                    workspace_id=ws1_id,
                    bucket_id=bucket["id"],
                    object_key="shots/hero.png",
                    data=b"conflict",
                    expected_version_id="wrong-version-id",
                )
            )
            raise AssertionError("Expected VersionConflictError")
        except VersionConflictError:
            pass

        # Restore onto another clean instance via portability export/import & compare digest + bytes
        export_tar = tmp_path / "machine-b-transfer.tar.gz"
        exp = client2.post("/v1/portability/export", headers=h2, json={"output_tar_path": str(export_tar)})
        assert exp.status_code == 200

    machine_b = create_app(StowpostConfig(data_dir=tmp_path / "machine_b"), enable_worker=False)
    with TestClient(machine_b) as client_b:
        setup_b = client_b.post(
            "/v1/auth/setup",
            json={"email": "admin-b@stowpost.local", "password": "AdminBPassword123!"},
        ).json()
        hb = {"Authorization": f"Bearer {setup_b['token']}"}
        imp_b = client_b.post(
            "/v1/portability/import",
            headers=hb,
            json={"archive_path": str(export_tar)},
        )
        assert imp_b.status_code == 200
        restored_objs = client_b.get("/v1/objects", headers=hb).json()["items"]
        assert len(restored_objs) == 1
        assert restored_objs[0]["sha256"] == expected_sha
        assert client_b.get(f"/v1/objects/{restored_objs[0]['id']}/download", headers=hb).content == payload
