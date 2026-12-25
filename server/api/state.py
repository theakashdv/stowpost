"""Shared application state container and observability registry."""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict

from prometheus_client import Counter, Gauge, Histogram

from core.config import StowpostConfig
from core.deployments.sites import SiteService
from core.events.bus import WorkspaceEventBus
from core.lifecycle.backup import BackupService
from core.lifecycle.gc import LifecycleGarbageCollector
from core.media.images import ImageService
from core.media.video import VideoService
from core.metadata.db import Database
from core.permissions.auth import AuthService, SecretBox
from core.storage.service import StorageService
from core.synchronization.engine import SyncEngine
from core.transfers.tus import TusUploadService
from providers.factory import ProviderRegistry
from providers.telegram.auth import TelegramAuthManager
from server.workers.runner import JobWorker

HTTP_REQUESTS = Counter("stowpost_http_requests_total", "Total HTTP requests", ["method", "route_group", "status"])
HTTP_LATENCY = Histogram("stowpost_http_request_duration_seconds", "HTTP request latency", ["route_group"])
CACHE_HITS = Counter("stowpost_media_cache_hits_total", "Media cache hits")
CACHE_MISSES = Counter("stowpost_media_cache_misses_total", "Media cache misses")
ACTIVE_TRANSFERS = Gauge("stowpost_active_transfers", "Active streaming transfers")


class BoundedTTLCache:
    """In-process bounded LRU+TTL cache for Profile A deployments."""

    def __init__(self, max_items: int = 512) -> None:
        self.max_items = max_items
        self._store: OrderedDict[str, tuple[float, object]] = OrderedDict()

    def get(self, key: str) -> object | None:
        entry = self._store.get(key)
        if not entry:
            return None
        exp, val = entry
        if time.monotonic() > exp:
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return val

    def set(self, key: str, value: object, ttl_seconds: int = 300) -> None:
        self._store[key] = (time.monotonic() + ttl_seconds, value)
        self._store.move_to_end(key)
        while len(self._store) > self.max_items:
            self._store.popitem(last=False)

    def invalidate_prefix(self, prefix: str) -> None:
        for k in [k for k in self._store if k.startswith(prefix)]:
            self._store.pop(k, None)


class AppContainer:
    """Owns all initialized STOWPOST services for API, Gateway, and embedded Worker."""

    def __init__(self, config: StowpostConfig | None = None) -> None:
        self.config = config or StowpostConfig()
        self.config.ensure_directories()
        self.db = Database(self.config)
        self.db.migrate()
        self.secrets = SecretBox(self.config)
        self.auth = AuthService(self.db, self.secrets)
        self.providers = ProviderRegistry(self.db, self.secrets)
        self.storage = StorageService(self.config, self.db, self.providers)
        self.images = ImageService(self.config, self.db)
        self.video = VideoService(self.config, self.db)
        self.sites = SiteService(self.config, self.db)
        self.sync = SyncEngine(self.db, self.storage)
        self.gc = LifecycleGarbageCollector(self.config, self.db, self.providers)
        self.backups = BackupService(self.config, self.db, self.providers)
        self.events = WorkspaceEventBus()
        self.telegram_auth = TelegramAuthManager()
        self.worker = JobWorker(self.config, self.db, self.storage, self.video, self.gc, self.backups)
        self.tus = TusUploadService(self.config, self.db, self.providers, self.storage, worker=self.worker)
        self.cache = BoundedTTLCache()
        self.gc.cleanup_startup_temps()

    def close(self) -> None:
        self.worker.stop()
        self.db.close()


def _strip_etag_token(raw: str) -> str:
    token = raw.strip()
    if token.startswith("W/"):
        token = token[2:].strip()
    return token.strip('"')


def etag_matches(header_value: str | None, etag: str) -> bool:
    if not header_value:
        return False
    target = _strip_etag_token(etag)
    for part in header_value.split(","):
        cleaned = _strip_etag_token(part)
        if cleaned == "*" or (cleaned and cleaned == target):
            return True
    return False


def if_range_matches(if_range: str | None, etag: str) -> bool:
    """Return True if no If-Range header was sent or its entity-tag matches current etag."""
    if not if_range or not if_range.strip():
        return True
    val = if_range.strip()
    if val.startswith('"') or val.startswith("W/"):
        return _strip_etag_token(val) == _strip_etag_token(etag)
    return val.strip('"') == _strip_etag_token(etag)


def compute_request_id(seed: str = "") -> str:
    return hashlib.sha256(f"{time.time_ns()}-{seed}".encode("utf-8")).hexdigest()[:16]
