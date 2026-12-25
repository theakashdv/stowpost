"""Provider factory and storage class routing."""

from __future__ import annotations

import json
from pathlib import Path

from core.metadata.db import Database
from core.permissions.auth import SecretBox
from core.storage.base import ProviderUnavailableError, StorageProvider
from providers.local.provider import LocalStorageProvider
from providers.s3.provider import S3StorageProvider
from providers.telegram.provider import TelegramStorageProvider


class ProviderRegistry:
    """Resolves configured storage providers and decrypts credentials on demand."""

    def __init__(self, db: Database, secrets: SecretBox) -> None:
        self.db = db
        self.secrets = secrets

    def get_provider(self, provider_id: str, workspace_id: str | None = None) -> StorageProvider:
        with self.db.read() as conn:
            if workspace_id:
                row = conn.execute(
                    "SELECT * FROM storage_providers WHERE id = ? AND workspace_id = ?",
                    (provider_id, workspace_id),
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM storage_providers WHERE id = ?", (provider_id,)).fetchone()
        if not row:
            raise ProviderUnavailableError(f"Storage provider {provider_id} not found")
        if not row["is_enabled"]:
            raise ProviderUnavailableError(f"Storage provider '{row['name']}' is disabled")

        cfg = json.loads(row["config_json"])
        creds = self.secrets.unseal(row["encrypted_secrets"]) if row["encrypted_secrets"] else {}
        kind = row["kind"]

        if kind == "local":
            return LocalStorageProvider(Path(cfg["root_dir"]))
        if kind in ("s3", "r2"):
            return S3StorageProvider(
                endpoint_url=cfg["endpoint_url"],
                bucket=cfg["bucket"],
                access_key=creds.get("access_key", ""),
                secret_key=creds.get("secret_key", ""),
                region=cfg.get("region", "us-east-1"),
                path_style=bool(cfg.get("path_style", kind == "s3")),
            )
        if kind == "telegram":
            return TelegramStorageProvider(
                api_id=int(cfg["api_id"]) if cfg.get("api_id") else None,
                api_hash=str(creds.get("api_hash", "")),
                session_string=str(creds.get("session_string", "")),
                peer_id=cfg.get("peer_id", "me"),
                allow_public_serving=bool(cfg.get("allow_public_serving", False)),
            )
        raise ProviderUnavailableError(f"Unsupported provider kind: {kind}")

    def resolve_for_storage_class(self, workspace_id: str, storage_class: str, fallback_provider_id: str) -> str:
        with self.db.read() as conn:
            row = conn.execute(
                """
                SELECT id FROM storage_providers
                WHERE workspace_id = ? AND storage_class_default = ? AND is_enabled = 1
                ORDER BY created_at ASC LIMIT 1
                """,
                (workspace_id, storage_class),
            ).fetchone()
        return row["id"] if row else fallback_provider_id
