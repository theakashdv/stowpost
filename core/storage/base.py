"""Provider-independent storage abstraction and capability contracts."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from enum import Enum
from typing import AsyncIterator, BinaryIO


class StorageClass(str, Enum):
    HOT = "HOT"
    WARM = "WARM"
    COLD = "COLD"
    TEMP = "TEMP"
    PRIVATE = "PRIVATE"
    BACKUP = "BACKUP"


class StorageError(Exception):
    """Base storage subsystem error."""


class UnsupportedProviderOperationError(StorageError):
    """Raised when a storage provider explicitly lacks a requested capability."""


class ObjectNotFoundError(StorageError):
    """Raised when a physical object does not exist on the target provider."""


class VersionConflictError(StorageError):
    """Raised when an expected_version_id precondition fails during replacement."""


class ProviderUnavailableError(StorageError):
    """Raised when the provider backend is offline or unreachable."""


class ProviderRateLimitError(StorageError):
    """Raised when a provider requests a cooldown (e.g. Telegram FLOOD_WAIT)."""

    def __init__(self, message: str, retry_after_seconds: int = 30) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    supports_range_read: bool
    supports_multipart_upload: bool
    supports_server_copy: bool
    supports_public_serving: bool
    supports_versioning: bool
    supports_deletion: bool
    max_object_bytes: int | None
    provider_kind: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class StorageObjectMeta:
    physical_key: str
    size_bytes: int
    sha256: str | None
    etag: str | None


@dataclass(frozen=True, slots=True)
class ProviderHealth:
    status: str  # 'healthy' | 'degraded' | 'unavailable'
    detail: str
    latency_ms: float


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    used_bytes: int
    available_bytes: int | None
    object_count: int


class StorageProvider(ABC):
    """Explicit contract implemented by all STOWPOST storage backends."""

    capabilities: ProviderCapabilities

    @abstractmethod
    async def put_object(self, physical_key: str, data: BinaryIO | bytes, content_length: int | None = None) -> StorageObjectMeta:
        ...

    @abstractmethod
    async def get_object(self, physical_key: str) -> AsyncIterator[bytes]:
        ...

    @abstractmethod
    async def head_object(self, physical_key: str) -> StorageObjectMeta:
        ...

    @abstractmethod
    async def delete_object(self, physical_key: str) -> None:
        ...

    @abstractmethod
    async def copy_object(self, source_key: str, dest_key: str) -> StorageObjectMeta:
        ...

    @abstractmethod
    async def list_objects(self, prefix: str = "", limit: int = 1000) -> list[StorageObjectMeta]:
        ...

    @abstractmethod
    async def read_range(self, physical_key: str, start: int, end_inclusive: int) -> AsyncIterator[bytes]:
        ...

    @abstractmethod
    async def initiate_multipart_upload(self, physical_key: str) -> str:
        ...

    @abstractmethod
    async def upload_part(self, physical_key: str, upload_id: str, part_number: int, data: bytes) -> StorageObjectMeta:
        ...

    @abstractmethod
    async def complete_multipart_upload(self, physical_key: str, upload_id: str, parts: list[tuple[int, str]]) -> StorageObjectMeta:
        ...

    @abstractmethod
    async def abort_multipart_upload(self, physical_key: str, upload_id: str) -> None:
        ...

    @abstractmethod
    async def check_health(self) -> ProviderHealth:
        ...

    @abstractmethod
    async def get_usage(self) -> ProviderUsage:
        ...

    @abstractmethod
    async def verify_integrity(self, physical_key: str, expected_sha256: str) -> bool:
        ...
