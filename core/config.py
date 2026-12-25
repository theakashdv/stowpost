"""Runtime configuration for STOWPOST."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path


def _find_binary(name: str, env_var: str) -> str | None:
    explicit = os.environ.get(env_var, "").strip()
    if explicit:
        return explicit
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt":
        candidates = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "RawSpark" / "ffmpeg" / "bin" / f"{name}.exe",
            Path("C:/ffmpeg/bin") / f"{name}.exe",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
    return None


@dataclass(slots=True)
class StowpostConfig:
    """Centralized, administrator-configurable runtime settings."""

    data_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("STOWPOST_DATA_DIR", "./stowpost_data")).resolve()
    )
    db_url: str = field(default_factory=lambda: os.environ.get("STOWPOST_DB_URL", "").strip())
    valkey_url: str = field(default_factory=lambda: os.environ.get("STOWPOST_VALKEY_URL", "").strip())
    host: str = field(default_factory=lambda: os.environ.get("STOWPOST_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.environ.get("STOWPOST_PORT", "8080")))
    base_domain: str = field(default_factory=lambda: os.environ.get("STOWPOST_BASE_DOMAIN", "localhost:8080"))
    sites_base_domain: str = field(
        default_factory=lambda: os.environ.get("STOWPOST_SITES_BASE_DOMAIN", "sites.localhost")
    )
    master_key: str = field(default_factory=lambda: os.environ.get("STOWPOST_MASTER_KEY", "").strip())
    cors_origins: list[str] = field(
        default_factory=lambda: [
            item.strip()
            for item in os.environ.get("STOWPOST_CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173").split(",")
            if item.strip()
        ]
    )
    ffmpeg_path: str | None = field(default_factory=lambda: _find_binary("ffmpeg", "STOWPOST_FFMPEG_PATH"))
    ffprobe_path: str | None = field(default_factory=lambda: _find_binary("ffprobe", "STOWPOST_FFPROBE_PATH"))

    # Security & resource limits (configurable by administrators)
    max_upload_bytes: int = field(
        default_factory=lambda: int(os.environ.get("STOWPOST_MAX_UPLOAD_BYTES", str(5 * 1024 * 1024 * 1024)))
    )
    max_image_pixels: int = field(
        default_factory=lambda: int(os.environ.get("STOWPOST_MAX_IMAGE_PIXELS", str(64_000_000)))
    )
    max_image_dimension: int = field(
        default_factory=lambda: int(os.environ.get("STOWPOST_MAX_IMAGE_DIMENSION", "4096"))
    )
    max_site_zip_bytes: int = field(
        default_factory=lambda: int(os.environ.get("STOWPOST_MAX_SITE_ZIP_BYTES", str(250 * 1024 * 1024)))
    )
    max_site_files: int = field(default_factory=lambda: int(os.environ.get("STOWPOST_MAX_SITE_FILES", "10000")))
    default_workspace_quota_bytes: int = field(
        default_factory=lambda: int(os.environ.get("STOWPOST_DEFAULT_QUOTA_BYTES", str(100 * 1024 * 1024 * 1024)))
    )

    # Temporary object TTL defaults (seconds)
    ttl_image_preview_sec: int = 3600
    ttl_incomplete_upload_sec: int = 86400
    ttl_generated_doc_sec: int = 86400
    ttl_build_artifact_sec: int = 3600
    ttl_share_link_sec: int = 900
    ttl_quarantine_sec: int = 86400
    ttl_api_cache_sec: int = 300
    ttl_search_cache_sec: int = 600

    # Telegram policy defaults
    allow_telegram_public_serving: bool = field(
        default_factory=lambda: os.environ.get("STOWPOST_TELEGRAM_PUBLIC_SERVING", "false").lower() == "true"
    )
    worker_poll_interval_sec: float = field(
        default_factory=lambda: float(os.environ.get("STOWPOST_WORKER_POLL_SEC", "1.0"))
    )
    enable_worker: bool = field(
        default_factory=lambda: os.environ.get("STOWPOST_ENABLE_WORKER", "true").lower() == "true"
    )

    @property
    def sqlite_path(self) -> Path:
        if self.db_url.startswith("sqlite:///"):
            return Path(self.db_url.removeprefix("sqlite:///")).resolve()
        return self.data_dir / "metadata" / "stowpost.db"

    @property
    def storage_root(self) -> Path:
        return self.data_dir / "storage"

    @property
    def media_cache_root(self) -> Path:
        return self.data_dir / "cache" / "media"

    @property
    def sites_root(self) -> Path:
        return self.data_dir / "sites"

    @property
    def temp_root(self) -> Path:
        return self.data_dir / "temp"

    @property
    def backups_root(self) -> Path:
        return self.data_dir / "backups"

    @property
    def secrets_root(self) -> Path:
        return self.data_dir / "secrets"

    def ensure_directories(self) -> None:
        for path in (
            self.data_dir,
            self.sqlite_path.parent,
            self.storage_root,
            self.media_cache_root,
            self.sites_root,
            self.temp_root,
            self.backups_root,
            self.secrets_root,
        ):
            path.mkdir(parents=True, exist_ok=True)
