"""Optional Telegram MTProto storage adapter honoring upstream constraints."""

from __future__ import annotations

import hashlib
import re
import time
from typing import AsyncIterator, BinaryIO

from core.storage.base import (
    ObjectNotFoundError,
    ProviderCapabilities,
    ProviderHealth,
    ProviderRateLimitError,
    ProviderUnavailableError,
    ProviderUsage,
    StorageObjectMeta,
    StorageProvider,
    UnsupportedProviderOperationError,
)

TELEGRAM_MAX_OBJECT_BYTES = 2_000_000_000
_FLOOD_WAIT_RE = re.compile(r"FLOOD_WAIT_(\d+)")


def normalize_phone_number(raw: str) -> str:
    """Ported from Telegram-Drive auth.rs: strict E.164 international phone validation."""
    trimmed = raw.strip()
    normalized: list[str] = []
    for idx, ch in enumerate(trimmed):
        if ch.isdigit() or (ch == "+" and idx == 0):
            normalized.append(ch)
        elif ch.isspace() or ch in "-().":
            continue
        else:
            raise ValueError("Enter the phone number in international format, for example +15551234567.")
    joined = "".join(normalized)
    if not joined.startswith("+"):
        raise ValueError("Enter the phone number in international format, starting with + and the country code.")
    digits = joined[1:]
    if not (7 <= len(digits) <= 15) or digits.startswith("0") or not digits.isdigit():
        raise ValueError("Enter a valid international phone number, for example +15551234567.")
    return joined


def parse_flood_wait_seconds(error_message: str) -> int | None:
    match = _FLOOD_WAIT_RE.search(error_message)
    return int(match.group(1)) if match else None


class TelegramStorageProvider(StorageProvider):
    """
    Optional Telegram storage adapter.

    Respects Telegram object limits (2,000,000,000 bytes), FLOOD_WAIT cooldowns,
    and disables public unauthenticated redistribution by default.
    """

    def __init__(
        self,
        *,
        api_id: int | None = None,
        api_hash: str = "",
        session_string: str = "",
        peer_id: str = "me",
        allow_public_serving: bool = False,
        transport: object | None = None,
    ) -> None:
        self.api_id = api_id
        self.api_hash = api_hash
        self.session_string = session_string
        self.peer_id = peer_id or "me"
        self.allow_public_serving = allow_public_serving
        self._transport = transport
        self._cooldown_until: float = 0.0
        self.capabilities = ProviderCapabilities(
            supports_range_read=False,
            supports_multipart_upload=False,
            supports_server_copy=False,
            supports_public_serving=allow_public_serving,
            supports_versioning=False,
            supports_deletion=True,
            max_object_bytes=TELEGRAM_MAX_OBJECT_BYTES,
            provider_kind="telegram",
        )

    def _require_ready(self) -> object:
        now = time.monotonic()
        if now < self._cooldown_until:
            remaining = max(1, int(self._cooldown_until - now))
            raise ProviderRateLimitError(f"Telegram FLOOD_WAIT cooldown active ({remaining}s remaining)", remaining)
        if self._transport is not None:
            return self._transport
        if not self.api_id or not self.api_hash or not self.session_string:
            raise ProviderUnavailableError(
                "Telegram provider is not authenticated; configure api_id, api_hash, and session or use local/S3 storage."
            )
        try:
            import telethon  # type: ignore  # noqa: F401
        except ImportError as exc:
            raise ProviderUnavailableError(
                "Optional 'telethon' package is not installed (`pip install stowpost[telegram]`)."
            ) from exc
        raise ProviderUnavailableError(
            "Telegram live MTProto client requires an active authorized session loop; offline or unconfigured."
        )

    def record_flood_wait(self, seconds: int) -> None:
        self._cooldown_until = max(self._cooldown_until, time.monotonic() + max(1, seconds))

    async def put_object(
        self, physical_key: str, data: BinaryIO | bytes, content_length: int | None = None
    ) -> StorageObjectMeta:
        body = data if isinstance(data, (bytes, bytearray)) else data.read()
        if len(body) > TELEGRAM_MAX_OBJECT_BYTES:
            raise ValueError(
                f"Object size {len(body)} exceeds Telegram 2,000,000,000-byte single-object limit"
            )
        transport = self._require_ready()
        if hasattr(transport, "put_object"):
            return await transport.put_object(physical_key, bytes(body))
        raise ProviderUnavailableError("Telegram transport does not implement put_object")

    async def get_object(self, physical_key: str) -> AsyncIterator[bytes]:
        transport = self._require_ready()
        if hasattr(transport, "get_object"):
            return await transport.get_object(physical_key)
        raise ObjectNotFoundError(f"Telegram object unavailable: {physical_key}")

    async def head_object(self, physical_key: str) -> StorageObjectMeta:
        transport = self._require_ready()
        if hasattr(transport, "head_object"):
            return await transport.head_object(physical_key)
        raise ObjectNotFoundError(f"Telegram object unavailable: {physical_key}")

    async def delete_object(self, physical_key: str) -> None:
        transport = self._require_ready()
        if hasattr(transport, "delete_object"):
            await transport.delete_object(physical_key)
            return
        raise ProviderUnavailableError("Telegram transport unavailable")

    async def copy_object(self, source_key: str, dest_key: str) -> StorageObjectMeta:
        raise UnsupportedProviderOperationError("Telegram provider does not support arbitrary server-side key copy")

    async def list_objects(self, prefix: str = "", limit: int = 1000) -> list[StorageObjectMeta]:
        transport = self._require_ready()
        if hasattr(transport, "list_objects"):
            return await transport.list_objects(prefix, limit)
        return []

    async def read_range(self, physical_key: str, start: int, end_inclusive: int) -> AsyncIterator[bytes]:
        raise UnsupportedProviderOperationError(
            "Direct uncached Telegram range streaming is disabled; stage or mirror object to local/S3 for range delivery."
        )

    async def initiate_multipart_upload(self, physical_key: str) -> str:
        raise UnsupportedProviderOperationError("Use local or S3 provider for native multipart upload")

    async def upload_part(self, physical_key: str, upload_id: str, part_number: int, data: bytes) -> StorageObjectMeta:
        raise UnsupportedProviderOperationError("Use local or S3 provider for native multipart upload")

    async def complete_multipart_upload(
        self, physical_key: str, upload_id: str, parts: list[tuple[int, str]]
    ) -> StorageObjectMeta:
        raise UnsupportedProviderOperationError("Use local or S3 provider for native multipart upload")

    async def abort_multipart_upload(self, physical_key: str, upload_id: str) -> None:
        raise UnsupportedProviderOperationError("Use local or S3 provider for native multipart upload")

    async def check_health(self) -> ProviderHealth:
        started = time.perf_counter()
        if time.monotonic() < self._cooldown_until:
            return ProviderHealth("degraded", "FLOOD_WAIT cooldown active", round((time.perf_counter() - started) * 1000, 2))
        if self._transport is not None:
            return ProviderHealth("healthy", "controlled Telegram transport connected", round((time.perf_counter() - started) * 1000, 2))
        if not self.api_id or not self.api_hash or not self.session_string:
            return ProviderHealth("unavailable", "not configured (Telegram is optional)", round((time.perf_counter() - started) * 1000, 2))
        return ProviderHealth("unavailable", "no active MTProto session", round((time.perf_counter() - started) * 1000, 2))

    async def get_usage(self) -> ProviderUsage:
        return ProviderUsage(used_bytes=0, available_bytes=None, object_count=0)

    async def verify_integrity(self, physical_key: str, expected_sha256: str) -> bool:
        digest = hashlib.sha256()
        stream = await self.get_object(physical_key)
        async for chunk in stream:
            digest.update(chunk)
        return digest.hexdigest() == expected_sha256.lower()
