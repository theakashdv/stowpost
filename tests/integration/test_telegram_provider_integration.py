"""Integration tests for Telegram MTProto auth manager, peer normalization, bucket routing, and provider migration."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from core.config import StowpostConfig
from core.storage.base import ProviderHealth, StorageObjectMeta
from providers.telegram.auth import TelegramAuthManager
from providers.telegram.provider import (
    TelegramStorageProvider,
    _extract_caption_key,
    _extract_caption_sha256,
    normalize_peer_target,
)
from server.api.app import create_app


class _FakeTelegramTransport:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def put_object(self, physical_key: str, data: bytes) -> StorageObjectMeta:
        self.blobs[physical_key] = data
        sha = hashlib.sha256(data).hexdigest()
        return StorageObjectMeta(physical_key=physical_key, size_bytes=len(data), sha256=sha, etag=sha[:32])

    async def get_object(self, physical_key: str):
        payload = self.blobs[physical_key]

        async def _gen():
            yield payload

        return _gen()

    async def head_object(self, physical_key: str) -> StorageObjectMeta:
        payload = self.blobs[physical_key]
        sha = hashlib.sha256(payload).hexdigest()
        return StorageObjectMeta(physical_key=physical_key, size_bytes=len(payload), sha256=sha, etag=sha[:32])

    async def delete_object(self, physical_key: str) -> None:
        self.blobs.pop(physical_key, None)

    async def list_objects(self, prefix: str = "", limit: int = 1000) -> list[StorageObjectMeta]:
        out: list[StorageObjectMeta] = []
        for k, payload in self.blobs.items():
            if k.startswith(prefix):
                sha = hashlib.sha256(payload).hexdigest()
                out.append(StorageObjectMeta(physical_key=k, size_bytes=len(payload), sha256=sha, etag=sha[:32]))
        return out[:limit]

    async def check_health(self) -> ProviderHealth:
        return ProviderHealth("healthy", "fake transport ok", 1.0)


def test_peer_normalization_and_caption_parsers() -> None:
    assert normalize_peer_target("#-1005754293758") == "-1005754293758"
    assert normalize_peer_target("") == "me"
    assert normalize_peer_target("  -1005754293758  ") == "-1005754293758"

    fake_msg = SimpleNamespace(
        raw_text="stowpost:ab12/cd34/ef56.blob\nsha256:" + ("a" * 64),
        message="",
    )
    assert _extract_caption_key(fake_msg) == "ab12/cd34/ef56.blob"
    assert _extract_caption_sha256(fake_msg) == "a" * 64


def test_telegram_auth_sealing_bucket_routing_and_safe_provider_delete(tmp_path: Path) -> None:
    app = create_app(StowpostConfig(data_dir=tmp_path / "data"))
    c = app.state.container
    fake_tg = _FakeTelegramTransport()

    # Monkeypatch Telegram provider instantiation to inject controlled in-memory transport while testing full DB/API wiring
    orig_get_provider = c.providers.get_provider

    def _patched_get_provider(provider_id: str, workspace_id: str | None = None):
        prov = orig_get_provider(provider_id, workspace_id)
        if isinstance(prov, TelegramStorageProvider):
            prov._transport = fake_tg
        return prov

    c.providers.get_provider = _patched_get_provider  # type: ignore[method-assign]

    with TestClient(app) as client:
        assert client.post(
            "/v1/auth/setup",
            json={"email": "admin@example.org", "password": "StrongPassword123!"},
        ).status_code == 200

        # Simulate completed server-side OTP/2FA challenge (no secrets exposed in REST responses)
        from providers.telegram.auth import _AuthChallenge
        import time

        challenge_id = "chal-test-123"
        c.telegram_auth._challenges[challenge_id] = _AuthChallenge(
            challenge_id=challenge_id,
            api_id=123456,
            api_hash="secret_api_hash_value",
            phone="+919876543210",
            phone_code_hash="pch",
            temp_session="",
            expires_at=time.monotonic() + 600,
            authorized=True,
            session_string="secret_telethon_session_string",
        )

        # Create Telegram provider using server-side challenge
        p_res = client.post(
            "/v1/providers",
            json={
                "name": "telegram-test1",
                "kind": "telegram",
                "storage_class_default": "WARM",
                "config": {"peer_id": "#-1005754293758"},
                "telegram_auth_challenge_id": challenge_id,
            },
        )
        assert p_res.status_code == 200, p_res.text
        p_data = p_res.json()
        tg_pid = p_data["id"]
        assert p_data["config"]["peer_id"] == "-1005754293758"
        assert p_data["health_status"] == "healthy"
        # Ensure secrets are never echoed in JSON responses
        dumped = json.dumps(p_data)
        assert "secret_api_hash_value" not in dumped
        assert "secret_telethon_session_string" not in dumped

        # Listing providers also never leaks encrypted secrets
        listed = client.get("/v1/providers").json()
        assert "secret_telethon_session_string" not in json.dumps(listed)

        # Create project & bucket on local-default initially
        proj_id = client.post("/v1/projects", json={"name": "Default", "slug": "default"}).json()["id"]
        local_pid = [p["id"] for p in listed if p["kind"] == "local"][0]
        b_res = client.post(
            "/v1/buckets",
            json={
                "project_id": proj_id,
                "name": "test1",
                "visibility": "private",
                "storage_class": "WARM",
                "default_provider_id": local_pid,
            },
        )
        assert b_res.status_code == 200
        bucket_id = b_res.json()["id"]

        # Upload file to local-default bucket
        up_res = client.post(
            "/v1/objects",
            data={"bucket_id": bucket_id, "object_key": "logo.png"},
            files={"file": ("logo.png", b"PNGDATA-12345", "image/png")},
        )
        assert up_res.status_code == 200
        obj_id = up_res.json()["id"]
        assert up_res.json()["locations"][0]["provider_id"] == local_pid

        # Deleting provider holding sole active copy or bucket default must fail 409
        assert client.delete(f"/v1/providers/{local_pid}").status_code == 409

        # Switch bucket default provider to Telegram & migrate existing files
        patch_b = client.patch(f"/v1/buckets/{bucket_id}", json={"default_provider_id": tg_pid})
        assert patch_b.status_code == 200
        assert patch_b.json()["default_provider_id"] == tg_pid

        mig_b = client.post(
            f"/v1/buckets/{bucket_id}/migrate",
            json={"target_provider_id": tg_pid, "keep_source": False},
        )
        assert mig_b.status_code == 200
        assert mig_b.json()["migrated_count"] == 1
        assert len(fake_tg.blobs) == 1

        # New upload to bucket test1 must now route directly to Telegram (bucket default wins over earlier local WARM provider!)
        up_tg = client.post(
            "/v1/objects",
            data={"bucket_id": bucket_id, "object_key": "page.html"},
            files={"file": ("page.html", b"<h1>Hello TG</h1>", "text/html")},
        )
        assert up_tg.status_code == 200
        assert up_tg.json()["locations"][0]["provider_id"] == tg_pid
        assert len(fake_tg.blobs) == 2

        # Download back from Telegram provider seamlessly
        dl = client.get(f"/v1/objects/{obj_id}/download")
        assert dl.status_code == 200
        assert dl.content == b"PNGDATA-12345"

        # Now local-default has 0 buckets and 0 active replicas, so deleting or switching peer works cleanly
        assert client.patch(f"/v1/providers/{tg_pid}", json={"config": {"peer_id": "me"}}).json()["config"]["peer_id"] == "me"

    app.state.container.close()
