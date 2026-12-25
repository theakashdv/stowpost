"""Live HTTP server integration tests for STOWPOST CLI and Python SDK."""

from __future__ import annotations

import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn

from apps.cli.main import main as cli_main
from core.config import StowpostConfig
from server.api.app import create_app

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "packages" / "sdk-python"))
from stowpost_sdk import StowpostClient


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_cli_and_python_sdk_against_live_server(tmp_path: Path) -> None:
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    cfg = StowpostConfig(data_dir=tmp_path / "live_data", host="127.0.0.1", port=port)
    app = create_app(cfg, enable_worker=True)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        # Wait for live socket readiness
        import httpx

        for _ in range(50):
            try:
                if httpx.get(f"{base_url}/v1/health", timeout=1.0).status_code == 200:
                    break
            except Exception:
                time.sleep(0.1)

        # CLI init + status
        assert cli_main(["--url", base_url, "status"]) == 0
        assert cli_main(["--url", base_url, "init", "--email", "cli@stowpost.local", "--password", "CliPassword123!"]) == 0

        # Obtain API key for SDK + CLI operations
        login = httpx.post(f"{base_url}/v1/auth/login", json={"email": "cli@stowpost.local", "password": "CliPassword123!"})
        sess_tok = login.json()["token"]
        api_key = httpx.post(
            f"{base_url}/v1/auth/api-keys",
            headers={"Authorization": f"Bearer {sess_tok}"},
            json={"name": "sdk-test", "scopes": ["*"]},
        ).json()["api_key"]

        # Python SDK roundtrip
        with StowpostClient(base_url, api_key=api_key) as sdk:
            assert sdk.health()["status"] == "ok"
            proj = sdk.create_project("SDK Project", "sdk-proj")
            bucket = sdk.create_bucket(proj["id"], "sdk-bucket", visibility="public")
            uploaded = sdk.upload_bytes(bucket["id"], "hello/sdk.txt", b"hello from sdk", "text/plain")
            assert sdk.download_bytes(uploaded["id"]) == b"hello from sdk"

        # CLI upload & verified SHA-256 download
        src_file = tmp_path / "cli_sample.txt"
        src_file.write_bytes(b"cli-verified-bytes")
        dl_file = tmp_path / "cli_downloaded.txt"
        assert cli_main(["--url", base_url, "--api-key", api_key, "upload", str(src_file), "--bucket-id", bucket["id"]]) == 0

        objs = httpx.get(f"{base_url}/v1/objects?bucket_id={bucket['id']}", headers={"X-API-Key": api_key}).json()["items"]
        cli_obj = next(o for o in objs if o["object_key"] == "cli_sample.txt")
        assert (
            cli_main(
                [
                    "--url",
                    base_url,
                    "--api-key",
                    api_key,
                    "download",
                    cli_obj["id"],
                    str(dl_file),
                    "--sha256",
                    cli_obj["sha256"],
                ]
            )
            == 0
        )
        assert dl_file.read_bytes() == b"cli-verified-bytes"
        assert cli_main(["--url", base_url, "--api-key", api_key, "backup"]) == 0
    finally:
        server.should_exit = True
        thread.join(timeout=5)
