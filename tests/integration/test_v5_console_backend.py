"""Integration tests for STOWPOST V5 Virtual Console backend endpoints."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from core.config import StowpostConfig
from server.api.app import create_app


def test_v5_console_terminal_editor_metrics_workspaces_and_prefs(tmp_path: Path) -> None:
    cfg = StowpostConfig(data_dir=tmp_path / "v5_data")
    app = create_app(cfg, enable_worker=False)
    with TestClient(app) as client:
        setup = client.post(
            "/v1/auth/setup",
            json={"email": "v5admin@stowpost.local", "password": "V5Password123!"},
        ).json()
        h = {"Authorization": f"Bearer {setup['token']}"}
        ws1_id = setup["user"]["workspace_id"]

        # 1. System telemetry returns real local_disk/cpu & never fabricates
        metrics = client.get("/v1/system/metrics", headers=h)
        assert metrics.status_code == 200
        m_json = metrics.json()
        assert m_json["local_disk"]["total_bytes"] > 0
        assert "http_requests_total" in m_json["application"]

        # 2. Virtual terminal executes authorized commands cleanly & blocks OS shell escape
        t_help = client.post("/v1/terminal/execute", headers=h, json={"command": "stowpost help"}).json()
        assert t_help["exit_code"] == 0 and "doctor" in t_help["output"]
        t_doc = client.post("/v1/terminal/execute", headers=h, json={"command": "stowpost doctor"}).json()
        assert t_doc["data"]["database"] == "ok"
        t_bad = client.post("/v1/terminal/execute", headers=h, json={"command": "rm -rf /"}).json()
        assert t_bad["exit_code"] == 127

        # Scoped API key cannot run buckets list without buckets:read scope
        ro_key = client.post(
            "/v1/auth/api-keys",
            headers=h,
            json={"name": "v5-obj-only", "scopes": ["objects:read"]},
        ).json()
        hk = {"X-API-Key": ro_key["api_key"]}
        assert client.post("/v1/terminal/execute", headers=hk, json={"command": "stowpost buckets"}).status_code == 403

        # 3. Projects, Buckets, Object Text Editor (optimistic 409 conflict), Rename, Versions & Site Deploy
        proj = client.post("/v1/projects", headers=h, json={"name": "V5", "slug": "v5"}).json()
        bucket = client.post(
            "/v1/buckets", headers=h, json={"project_id": proj["id"], "name": "configs", "visibility": "public"}
        ).json()
        obj = client.post(
            "/v1/objects",
            headers=h,
            data={"bucket_id": bucket["id"], "object_key": "site/index.html"},
            files={"file": ("index.html", b"<h1>v1</h1>", "text/html")},
        ).json()
        v1_id = obj["current_version_id"]

        txt = client.get(f"/v1/objects/{obj['id']}/content", headers=h).json()
        assert txt["content"] == "<h1>v1</h1>"

        # Save edit with matching version succeeds -> creates v2
        upd = client.put(
            f"/v1/objects/{obj['id']}/content",
            headers=h,
            json={"content": "<h1>v2</h1>", "expected_version_id": v1_id},
        )
        assert upd.status_code == 200

        # Stale expected_version_id triggers 409 conflict
        stale = client.put(
            f"/v1/objects/{obj['id']}/content",
            headers=h,
            json={"content": "<h1>stale</h1>", "expected_version_id": v1_id},
        )
        assert stale.status_code == 409

        # List versions & restore v1
        vers = client.get(f"/v1/objects/{obj['id']}/versions", headers=h).json()
        assert len(vers) == 2
        assert client.post(f"/v1/objects/{obj['id']}/versions/1/restore", headers=h).status_code == 200
        assert client.get(f"/v1/objects/{obj['id']}/content", headers=h).json()["content"] == "<h1>v1</h1>"

        # Rename object safely
        ren = client.post(f"/v1/objects/{obj['id']}/rename", headers=h, json={"new_key": "site/home.html"})
        assert ren.status_code == 200 and ren.json()["object_key"] == "site/home.html"

        # Deploy files dict directly to static site + compare deployments
        site = client.post(
            "/v1/sites",
            headers=h,
            json={"project_id": proj["id"], "slug": "v5demo", "name": "V5 Demo"},
        ).json()
        d1 = client.post(
            f"/v1/sites/{site['id']}/files-deploy",
            headers=h,
            json={"files": {"index.html": "<h1>Release 1</h1>"}},
        ).json()
        d2 = client.post(
            f"/v1/sites/{site['id']}/files-deploy",
            headers=h,
            json={"files": {"index.html": "<h1>Release 2 updated</h1>", "about.html": "<p>About</p>"}},
        ).json()
        cmp_res = client.get(f"/v1/sites/{site['id']}/compare?left_id={d1['id']}&right_id={d2['id']}", headers=h)
        assert cmp_res.status_code == 200
        diff = cmp_res.json()["diff"]
        assert "about.html" in diff["added"]
        assert "index.html" in diff["size_changed"]
        assert "Release 2" in client.get("/sites/v5demo/").text

        # 4. Event bus history captures recent operations
        ev_hist = client.get("/v1/events/history", headers=h).json()
        assert any(e["event_type"] == "site.deployed" for e in ev_hist["items"])

        # 5. Preferences persistence strips secret keys and saves mode/layout
        save_pref = client.put(
            "/v1/console/preferences",
            headers=h,
            json={
                "mode": "desktop",
                "theme": "dark",
                "density": "comfortable",
                "state": {"activeAppId": "explorer", "token": "MUST_BE_STRIPPED", "windows": []},
            },
        )
        assert save_pref.status_code == 200
        loaded_pref = client.get("/v1/console/preferences", headers=h).json()
        assert loaded_pref["mode"] == "desktop"
        assert "token" not in loaded_pref["state"]

        # 6. Multi-workspace creation & switching
        ws2 = client.post("/v1/workspaces", headers=h, json={"name": "Second WS"}).json()
        all_ws = client.get("/v1/workspaces/all", headers=h).json()
        assert len(all_ws) == 2
        sw = client.post("/v1/workspaces/switch", headers=h, json={"workspace_id": ws2["id"]})
        assert sw.status_code == 200
        assert client.get("/v1/auth/me", headers=h).json()["workspace_id"] == ws2["id"]
        # Switch back cleanly
        assert client.post("/v1/workspaces/switch", headers=h, json={"workspace_id": ws1_id}).status_code == 200

        # 7. Job cancel + retry endpoint check
        jid = app.state.container.worker.enqueue(ws1_id, "nonexistent", {}, max_attempts=1)
        assert asyncio.run(app.state.container.worker.process_one()) is True
        assert client.post(f"/v1/jobs/{jid}/retry", headers=h).status_code == 200
        assert client.post(f"/v1/jobs/{jid}/cancel", headers=h).status_code == 200
