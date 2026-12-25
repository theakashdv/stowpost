"""Integration tests for STOWPOST v2.0 DAM, Search Operators, Automation Workflows, Plugins, MCP, and Doctor."""

from __future__ import annotations

import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from apps.cli.main import run_doctor
from core.config import StowpostConfig
from server.api.app import create_app


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (128, 128), (29, 78, 216)).save(buf, format="PNG")
    return buf.getvalue()


def test_dam_search_operators_workflows_plugins_and_mcp(tmp_path: Path) -> None:
    cfg = StowpostConfig(data_dir=tmp_path / "dx_data")
    app = create_app(cfg, enable_worker=False)
    with TestClient(app) as client:
        setup = client.post(
            "/v1/auth/setup",
            json={"email": "dx@foundry.local", "password": "DxPassword123!"},
        ).json()
        h = {"Authorization": f"Bearer {setup['token']}"}

        proj = client.post("/v1/projects", headers=h, json={"name": "DX", "slug": "dx"}).json()
        bucket = client.post(
            "/v1/buckets", headers=h, json={"project_id": proj["id"], "name": "media-assets", "visibility": "public"}
        ).json()

        png = _png_bytes()
        img1 = client.post(
            "/v1/objects",
            headers=h,
            data={"bucket_id": bucket["id"], "object_key": "shots/cover.png"},
            files={"file": ("cover.png", png, "image/png")},
        ).json()
        img2 = client.post(
            "/v1/objects",
            headers=h,
            data={"bucket_id": bucket["id"], "object_key": "shots/cover-dup.png"},
            files={"file": ("cover-dup.png", png, "image/png")},
        ).json()
        doc1 = client.post(
            "/v1/objects",
            headers=h,
            data={"bucket_id": bucket["id"], "object_key": "notes/spec.txt"},
            files={"file": ("spec.txt", b"hello-search", "text/plain")},
        ).json()

        # DAM Tags (via both /v1/objects/{id}/tags and /v1/tags) & Collections & Duplicates
        assert client.post(
            f"/v1/objects/{img1['id']}/tags",
            headers=h,
            json={"tag": "release", "color": "cobalt"},
        ).status_code == 200
        tags = client.get(f"/v1/objects/{img1['id']}/tags", headers=h).json()
        assert any(t["tag"] == "release" for t in tags)

        col = client.post(
            "/v1/collections",
            headers=h,
            json={"name": "Launch Kit", "color_label": "cobalt"},
        ).json()
        assert client.post(f"/v1/collections/{col['id']}/items", headers=h, json={"object_id": img1["id"]}).status_code == 200
        col_items = client.get(f"/v1/collections/{col['id']}/items", headers=h).json()
        assert len(col_items) == 1

        share_col = client.post(f"/v1/collections/{col['id']}/share", headers=h, json={"expires_in_seconds": 3600}).json()
        assert client.get(f"/v1/collections/shared/{share_col['token']}").status_code == 200

        dupes = client.get("/v1/duplicates", headers=h).json()
        assert len(dupes["groups"]) >= 1

        # Search operators
        assert client.get("/v1/search?q=type:image tag:release", headers=h).json()["total"] == 1
        assert client.get("/v1/search?q=mime:image/* ext:png", headers=h).json()["total"] == 2
        assert client.get("/v1/search?q=is:duplicate", headers=h).json()["total"] == 2
        assert client.get("/v1/search?q=provider:local spec", headers=h).json()["total"] == 1

        # Batch tag & export zip
        assert client.post(
            "/v1/batch",
            headers=h,
            json={"action": "tag", "object_ids": [img2["id"], doc1["id"]], "tag": "batch-ok"},
        ).status_code == 200
        z_resp = client.post(
            "/v1/batch",
            headers=h,
            json={"action": "export_zip", "object_ids": [img1["id"], doc1["id"]]},
        )
        assert z_resp.status_code == 200
        assert z_resp.headers["content-type"] == "application/zip"

        # Declarative YAML workflow + SSRF check
        wf_yaml = """
name: process-public-images
on:
  event: object.created
  bucket: media-assets
conditions:
  content_type: image/*
actions:
  - create_thumbnail:
      width: 120
  - write_audit: true
"""
        wf = client.post("/v1/workflows", headers=h, json={"yaml_spec": wf_yaml}).json()
        run_res = client.post(
            f"/v1/workflows/{wf['id']}/run",
            headers=h,
            json={
                "event": {
                    "event_type": "object.created",
                    "bucket": "media-assets",
                    "object_id": img1["id"],
                    "content_type": "image/png",
                },
                "dry_run": False,
            },
        ).json()
        assert run_res["status"] == "completed"
        assert len(client.get("/v1/workflows/runs", headers=h).json()) >= 1

        # SSRF guard on private IP webhook URL
        bad_wf = client.post(
            "/v1/workflows",
            headers=h,
            json={
                "name": "ssrf-block",
                "event_type": "object.created",
                "actions": [{"trigger_webhook": {"url": "http://127.0.0.1:9999/hook"}}],
            },
        )
        assert bad_wf.status_code == 400

        # Reference Plugin registration, permission enforcement, and execution
        reg = client.post("/v1/plugins", headers=h, json={"plugin_name": "reference_webhook"}).json()
        assert client.post(f"/v1/plugins/{reg['id']}/test", headers=h).status_code == 200
        # Missing granted permission -> 403
        assert (
            client.post(
                f"/v1/plugins/{reg['id']}/execute",
                headers=h,
                json={"payload": {"event": "test"}, "granted_permissions": []},
            ).status_code
            == 403
        )
        exec_ok = client.post(
            f"/v1/plugins/{reg['id']}/execute",
            headers=h,
            json={
                "payload": {
                    "event": "object.created",
                    "url": "https://93.184.216.34/hook",
                    "dry_run": True,
                },
                "granted_permissions": ["events:receive", "webhooks:send", "audit:write"],
            },
        )
        assert exec_ok.status_code == 200
        assert exec_ok.json()["output"]["status"] == "dry_run"

        # MCP Server (JSON-RPC 2.0) — 20 tools + bounded responses
        init_mcp = client.post("/v1/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}).json()
        assert init_mcp["result"]["serverInfo"]["name"] == "stowpost-mcp"

        tools_resp = client.post("/v1/mcp", headers=h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()
        tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
        assert len(tool_names) == 20
        assert "stowpost_search_files" in tool_names
        assert "stowpost_validate_configuration" in tool_names

        call_search = client.post(
            "/v1/mcp",
            headers=h,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "stowpost_search_files", "arguments": {"query": "type:image"}},
            },
        ).json()
        assert call_search["result"]["isError"] is False
        parsed_payload = json.loads(call_search["result"]["content"][0]["text"])
        assert parsed_payload["total"] == 2

        # Local doctor diagnostic check
        doc_report = run_doctor("http://127.0.0.1:1", None)
        assert doc_report["version"] == "2.0.0"
