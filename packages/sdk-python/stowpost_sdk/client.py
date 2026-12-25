"""Official Python SDK for STOWPOST v2.0 (FOUNDRY)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx


class StowpostClient:
    """Typed client for the STOWPOST v1/v2 REST API."""

    def __init__(self, base_url: str, api_key: str | None = None, timeout: float = 60.0) -> None:
        headers = {"X-API-Key": api_key} if api_key else {}
        self._client = httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout)

    @classmethod
    def from_env(cls) -> "StowpostClient":
        return cls(
            base_url=os.environ.get("STOWPOST_URL", "http://127.0.0.1:8080"),
            api_key=os.environ.get("STOWPOST_API_KEY") or os.environ.get("STOWPOST_TOKEN"),
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "StowpostClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def health(self) -> dict[str, Any]:
        r = self._client.get("/v1/health")
        r.raise_for_status()
        return r.json()

    def create_project(self, name: str, slug: str, description: str = "") -> dict[str, Any]:
        r = self._client.post("/v1/projects", json={"name": name, "slug": slug, "description": description})
        r.raise_for_status()
        return r.json()

    def create_bucket(self, project_id: str, name: str, visibility: str = "private") -> dict[str, Any]:
        r = self._client.post("/v1/buckets", json={"project_id": project_id, "name": name, "visibility": visibility})
        r.raise_for_status()
        return r.json()

    def upload_bytes(
        self, bucket_id: str, object_key: str, content: bytes, mime_type: str = "application/octet-stream", ttl_seconds: int | None = None
    ) -> dict[str, Any]:
        data: dict[str, str] = {"bucket_id": bucket_id, "object_key": object_key}
        if ttl_seconds is not None:
            data["ttl_seconds"] = str(ttl_seconds)
        r = self._client.post(
            "/v1/temp" if ttl_seconds is not None else "/v1/objects",
            data=data,
            files={"file": (Path(object_key).name, content, mime_type)},
        )
        r.raise_for_status()
        return r.json()

    def download_bytes(self, object_id: str) -> bytes:
        r = self._client.get(f"/v1/objects/{object_id}/download")
        r.raise_for_status()
        return r.content

    def delete_object(self, object_id: str) -> dict[str, Any]:
        r = self._client.delete(f"/v1/objects/{object_id}")
        r.raise_for_status()
        return r.json()

    def signed_url(self, object_id: str, expires_in_seconds: int = 900) -> dict[str, Any]:
        r = self._client.post(f"/v1/objects/{object_id}/signed-url", json={"expires_in_seconds": expires_in_seconds})
        r.raise_for_status()
        return r.json()

    def search(self, query: str) -> dict[str, Any]:
        r = self._client.get("/v1/search", params={"q": query})
        r.raise_for_status()
        return r.json()

    def create_pool(self, name: str, purpose: str = "general", storage_class: str = "WARM") -> dict[str, Any]:
        r = self._client.post("/v1/pools", json={"name": name, "purpose": purpose, "storage_class": storage_class})
        r.raise_for_status()
        return r.json()

    def image_url(self, object_id: str, *, width: int | None = None, fmt: str = "webp") -> str:
        params = [f"format={fmt}"]
        if width is not None:
            params.append(f"w={width}")
        return f"{self._client.base_url}/images/{object_id}?{'&'.join(params)}"

    def create_site(self, project_id: str, slug: str, name: str) -> dict[str, Any]:
        r = self._client.post("/v1/sites", json={"project_id": project_id, "slug": slug, "name": name})
        r.raise_for_status()
        return r.json()

    def deploy_zip(self, site_id: str, zip_bytes: bytes) -> dict[str, Any]:
        r = self._client.post(
            f"/v1/sites/{site_id}/deployments",
            files={"file": ("site.zip", zip_bytes, "application/zip")},
        )
        r.raise_for_status()
        return r.json()
