"""Full 30-step End-to-End Acceptance Scenario test against live STOWPOST stack."""

from __future__ import annotations

import hashlib
import io
import subprocess
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from core.config import StowpostConfig
from server.api.app import create_app


def _make_png_bytes(width: int = 320, height: int = 240) -> bytes:
    img = Image.new("RGB", (width, height), color=(29, 78, 216))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_mp4_bytes(ffmpeg_path: str, tmp_dir: Path) -> bytes:
    out = tmp_dir / "sample.mp4"
    proc = subprocess.run(
        [
            ffmpeg_path,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"ffmpeg failed: {proc.stderr}"
    return out.read_bytes()


def _zip_files(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_end_to_end_30_step_acceptance(tmp_path: Path) -> None:
    data_dir = tmp_path / "stowpost_data"
    cfg = StowpostConfig(data_dir=data_dir)

    app = create_app(cfg, enable_worker=False)
    with TestClient(app) as client:
        # 1-3: Health & First administrator setup
        h = client.get("/v1/health").json()
        assert h["status"] == "ok"
        assert h["needs_setup"] is True

        setup = client.post(
            "/v1/auth/setup",
            json={
                "email": "admin@stowpost.local",
                "display_name": "Principal Admin",
                "password": "StrongPassword123!",
                "workspace_name": "Primary Infra",
            },
        )
        assert setup.status_code == 200
        token = setup.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 4: Verify local storage provider is active and healthy
        providers = client.get("/v1/providers", headers=headers).json()
        assert len(providers) == 1
        assert providers[0]["kind"] == "local"
        health_res = client.post(f"/v1/providers/{providers[0]['id']}/test", headers=headers).json()
        assert health_res["status"] == "healthy"

        # 5: Optionally register Telegram provider (disconnected/unavailable without creds)
        tg_res = client.post(
            "/v1/providers",
            headers=headers,
            json={
                "name": "telegram-optional",
                "kind": "telegram",
                "storage_class_default": "COLD",
                "config": {"phone": "+1 555 123 4567", "allow_public_serving": False},
            },
        )
        assert tg_res.status_code == 200
        tg_id = tg_res.json()["id"]
        tg_health = client.post(f"/v1/providers/{tg_id}/test", headers=headers).json()
        assert tg_health["status"] == "unavailable"

        # 6-8: Create project, public media bucket, and private document bucket
        proj = client.post(
            "/v1/projects", headers=headers, json={"name": "Main App", "slug": "main-app"}
        ).json()
        pub_bucket = client.post(
            "/v1/buckets",
            headers=headers,
            json={"project_id": proj["id"], "name": "public-media", "visibility": "public"},
        ).json()
        priv_bucket = client.post(
            "/v1/buckets",
            headers=headers,
            json={"project_id": proj["id"], "name": "private-docs", "visibility": "private"},
        ).json()

        # 9-10: Upload image & request optimized WebP variant (MISS then HIT + ETag 304)
        png_bytes = _make_png_bytes(640, 480)
        up_img = client.post(
            "/v1/objects",
            headers=headers,
            data={"bucket_id": pub_bucket["id"], "object_key": "hero/banner.png"},
            files={"file": ("banner.png", png_bytes, "image/png")},
        )
        assert up_img.status_code == 200
        img_id = up_img.json()["id"]

        img_resp1 = client.get(f"/images/{img_id}?w=240&format=webp")
        assert img_resp1.status_code == 200
        assert img_resp1.headers["content-type"] == "image/webp"
        assert img_resp1.headers["x-cache"] == "MISS"

        img_resp2 = client.get(f"/images/{img_id}?w=240&format=webp")
        assert img_resp2.status_code == 200
        assert img_resp2.headers["x-cache"] == "HIT"

        etag = img_resp2.headers["etag"]
        assert client.get(f"/images/{img_id}?w=240&format=webp", headers={"If-None-Match": etag}).status_code == 304

        # 12-14: Upload video (real FFmpeg sample), stream via HTTP Range, seek, HLS
        if cfg.ffmpeg_path:
            mp4_bytes = _make_mp4_bytes(cfg.ffmpeg_path, tmp_path)
        else:
            mp4_bytes = b"\x00\x00\x00\x18ftypmp42" + b"A" * 8192
        up_vid = client.post(
            "/v1/objects",
            headers=headers,
            data={"bucket_id": pub_bucket["id"], "object_key": "clips/demo.mp4"},
            files={"file": ("demo.mp4", mp4_bytes, "video/mp4")},
        )
        assert up_vid.status_code == 200
        vid_id = up_vid.json()["id"]

        head_vid = client.head(f"/videos/{vid_id}")
        assert head_vid.status_code == 200
        assert head_vid.headers["accept-ranges"] == "bytes"
        assert int(head_vid.headers["content-length"]) == len(mp4_bytes)

        r1 = client.get(f"/videos/{vid_id}", headers={"Range": "bytes=0-1023"})
        assert r1.status_code == 206
        assert r1.content == mp4_bytes[:1024]

        mid = len(mp4_bytes) // 2
        r2 = client.get(f"/videos/{vid_id}", headers={"Range": f"bytes={mid}-{mid + 511}"})
        assert r2.status_code == 206
        assert r2.content == mp4_bytes[mid : mid + 512]

        r_tail = client.get(f"/videos/{vid_id}", headers={"Range": "bytes=-256"})
        assert r_tail.status_code == 206
        assert r_tail.content == mp4_bytes[-256:]

        assert client.get(f"/videos/{vid_id}", headers={"Range": f"bytes={len(mp4_bytes) + 10}-"}).status_code == 416

        if cfg.ffmpeg_path:
            proc_res = client.post(f"/v1/videos/{vid_id}/process?sync_mode=true", headers=headers)
            assert proc_res.status_code == 200
            hls_master = client.get(f"/videos/{vid_id}/hls/master.m3u8")
            assert hls_master.status_code == 200
            assert "#EXTM3U" in hls_master.text
            assert client.get(f"/videos/{vid_id}/poster").status_code == 200

        # 15-18: Private document, unauthenticated denial, temporary share link + expiration
        doc_bytes = b"Confidential architecture specs\n"
        doc_sha = hashlib.sha256(doc_bytes).hexdigest()
        up_doc = client.post(
            "/v1/objects",
            headers=headers,
            data={"bucket_id": priv_bucket["id"], "object_key": "specs/secret.txt"},
            files={"file": ("secret.txt", doc_bytes, "text/plain")},
        )
        assert up_doc.status_code == 200
        doc_id = up_doc.json()["id"]

        # Unauthenticated requests denied (fresh client without session cookie)
        anon_client = TestClient(app)
        assert anon_client.get(f"/v1/objects/{doc_id}/download").status_code == 401
        assert anon_client.get(f"/videos/{doc_id}").status_code == 401

        # Temporary share link
        share = client.post(
            "/v1/shares",
            headers=headers,
            json={"object_id": doc_id, "expires_in_seconds": 1},
        ).json()
        assert client.get(share["url"]).content == doc_bytes
        time.sleep(1.2)
        assert client.get(share["url"]).status_code == 410

        # Temporary object expiration + GC
        tmp_obj = client.post(
            "/v1/temp",
            headers=headers,
            data={"bucket_id": priv_bucket["id"], "object_key": "tmp/ephemeral.txt", "ttl_seconds": "1"},
            files={"file": ("ephemeral.txt", b"short-lived", "text/plain")},
        ).json()
        time.sleep(1.2)
        assert client.get(f"/v1/objects/{tmp_obj['id']}", headers=headers).status_code == 404
        gc_res = client.post("/v1/temp/gc", headers=headers).json()
        assert gc_res["expired_objects"] >= 1

        # 11 & 19-23: Deploy static website v1 referencing STOWPOST image/video, deploy v2, rollback to v1
        site = client.post(
            "/v1/sites",
            headers=headers,
            json={"project_id": proj["id"], "slug": "demo-portal", "name": "Demo Portal", "spa_fallback": True},
        ).json()

        html_v1 = (
            f"<!doctype html><html><body><h1>v1</h1>"
            f'<img src="/images/{img_id}?w=240&format=webp">'
            f'<video src="/videos/{vid_id}"></video></body></html>'
        ).encode("utf-8")
        dep1 = client.post(
            f"/v1/sites/{site['id']}/deployments",
            headers=headers,
            files={"file": ("v1.zip", _zip_files({"index.html": html_v1}), "application/zip")},
        ).json()
        assert dep1["version_number"] == 1
        assert "<h1>v1</h1>" in client.get("/sites/demo-portal/").text
        # SPA fallback serves index.html for extensionless client route
        assert "<h1>v1</h1>" in client.get("/sites/demo-portal/dashboard/overview").text

        dep2 = client.post(
            f"/v1/sites/{site['id']}/deployments",
            headers=headers,
            files={"file": ("v2.zip", _zip_files({"index.html": b"<h1>v2</h1>"}), "application/zip")},
        ).json()
        assert dep2["version_number"] == 2
        assert "<h1>v2</h1>" in client.get("/sites/demo-portal/").text

        rb = client.post(f"/v1/sites/{site['id']}/rollback/{dep1['id']}", headers=headers)
        assert rb.status_code == 200
        assert "<h1>v1</h1>" in client.get("/sites/demo-portal/").text

        # 28: Create backup while server is running
        backup = client.post("/v1/backups", headers=headers).json()
        assert backup["object_count"] >= 3

    # 24-27: Restart server on the same data_dir and verify persistence + independence from Telegram
    app_restarted = create_app(cfg, enable_worker=False)
    with TestClient(app_restarted) as client2:
        login = client2.post(
            "/v1/auth/login",
            json={"email": "admin@stowpost.local", "password": "StrongPassword123!"},
        )
        assert login.status_code == 200
        h2 = {"Authorization": f"Bearer {login.json()['token']}"}

        # Public assets & static site remain accessible even with Telegram unavailable
        assert client2.get(f"/images/{img_id}?w=240&format=webp").status_code == 200
        assert "<h1>v1</h1>" in client2.get("/sites/demo-portal/").text
        assert client2.get(f"/v1/objects/{doc_id}/download", headers=h2).content == doc_bytes

        # 29-30: Restore backup into isolated directory and verify checksums
        isolated_dir = tmp_path / "isolated_restore"
        restore = client2.post(
            "/v1/backups/restore-verify",
            headers=h2,
            json={"archive_path": backup["archive_path"], "target_dir": str(isolated_dir)},
        )
        assert restore.status_code == 200
        rdata = restore.json()
        assert rdata["status"] == "verified"
        assert rdata["failed_files"] == 0
        assert rdata["verified_files"] >= 3
        shas = {d["sha256"] for d in rdata["details"] if "sha256" in d}
        assert doc_sha in shas
