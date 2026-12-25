"""Optional Telegram MTProto storage adapter honoring upstream constraints."""

from __future__ import annotations

import hashlib
import re
import tempfile
import time
from pathlib import Path
from typing import Any, AsyncIterator, BinaryIO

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
_CAPTION_SHA_RE = re.compile(r"^sha256:([0-9a-fA-F]{64})$", re.MULTILINE)
_CAPTION_KEY_PREFIX = "stowpost:"
_STAGE_CHUNK_BYTES = 256 * 1024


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


def normalize_peer_target(raw_peer: str) -> str:
    """Normalize URL hashes or chat links (e.g. '#-1005754293758') into canonical peer strings."""
    cleaned = (raw_peer or "me").strip()
    if cleaned.startswith("#"):
        cleaned = cleaned[1:].strip()
    if not cleaned:
        return "me"
    return cleaned


def _extract_caption_key(message: Any) -> str | None:
    text = getattr(message, "raw_text", None) or getattr(message, "message", None) or ""
    for line in str(text).splitlines():
        s = line.strip()
        if s.startswith(_CAPTION_KEY_PREFIX):
            return s[len(_CAPTION_KEY_PREFIX) :].strip()
    return None


def _extract_caption_sha256(message: Any) -> str | None:
    text = getattr(message, "raw_text", None) or getattr(message, "message", None) or ""
    m = _CAPTION_SHA_RE.search(str(text))
    return m.group(1).lower() if m else None


class TelegramStorageProvider(StorageProvider):
    """
    Optional Telegram storage adapter backed by live Telethon MTProto or injected test transport.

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
        self.peer_id = normalize_peer_target(peer_id)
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

    def _check_cooldown(self) -> None:
        now = time.monotonic()
        if now < self._cooldown_until:
            remaining = max(1, int(self._cooldown_until - now))
            raise ProviderRateLimitError(f"Telegram FLOOD_WAIT cooldown active ({remaining}s remaining)", remaining)

    def _require_ready(self) -> object:
        self._check_cooldown()
        if self._transport is not None:
            return self._transport
        if not self.api_id or not self.api_hash or not self.session_string:
            raise ProviderUnavailableError(
                "Telegram provider is not authenticated; connect via OTP login or provide api_id, api_hash, and session_string."
            )
        try:
            import telethon  # type: ignore  # noqa: F401
        except ImportError as exc:
            raise ProviderUnavailableError(
                "Optional 'telethon' package is not installed (`pip install telethon`)."
            ) from exc
        return None

    def record_flood_wait(self, seconds: int) -> None:
        self._cooldown_until = max(self._cooldown_until, time.monotonic() + max(1, seconds))

    def _translate_error(self, exc: Exception) -> Exception:
        seconds = getattr(exc, "seconds", None) or parse_flood_wait_seconds(str(exc))
        if seconds:
            self.record_flood_wait(int(seconds))
            return ProviderRateLimitError(f"Telegram FLOOD_WAIT ({int(seconds)}s)", int(seconds))
        return ProviderUnavailableError(f"Telegram transport error: {exc}")

    async def _connect_live_client(self):
        self._check_cooldown()
        if not self.api_id or not self.api_hash or not self.session_string:
            raise ProviderUnavailableError(
                "Telegram provider is not authenticated; connect via OTP login or configure credentials."
            )
        try:
            from telethon import TelegramClient  # type: ignore
            from telethon.sessions import StringSession  # type: ignore
        except ImportError as exc:
            raise ProviderUnavailableError(
                "Optional 'telethon' package is not installed (`pip install telethon`)."
            ) from exc

        client = TelegramClient(StringSession(self.session_string), int(self.api_id), self.api_hash)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                raise ProviderUnavailableError("Telegram session is no longer authorized; re-authenticate provider.")
            return client
        except ProviderUnavailableError:
            raise
        except Exception as exc:
            await client.disconnect()
            raise self._translate_error(exc) from exc

    async def _resolve_entity(self, client: Any) -> Any:
        target = self.peer_id
        if target.lower() == "me":
            return await client.get_input_entity("me")

        try:
            numeric_id = int(target)
        except ValueError:
            numeric_id = None

        if numeric_id is not None:
            try:
                return await client.get_input_entity(numeric_id)
            except Exception:
                pass
            raw_channel_id = int(target[4:]) if target.startswith("-100") and len(target) > 4 else abs(numeric_id)
            async for dialog in client.iter_dialogs(limit=250):
                if getattr(dialog, "id", None) == numeric_id:
                    return dialog.input_entity
                entity = getattr(dialog, "entity", None)
                if getattr(entity, "id", None) == raw_channel_id and target.startswith("-100"):
                    return dialog.input_entity
            raise ProviderUnavailableError(
                f"Telegram peer '{target}' not accessible in dialogs. Confirm the account joined/created this channel."
            )

        try:
            return await client.get_input_entity(target)
        except Exception:
            async for dialog in client.iter_dialogs(limit=250):
                entity = getattr(dialog, "entity", None)
                if getattr(dialog, "name", None) == target or getattr(entity, "username", None) == target.lstrip("@"):
                    return dialog.input_entity
            raise ProviderUnavailableError(f"Telegram peer '{target}' could not be resolved.")

    async def _find_message(self, client: Any, entity: Any, physical_key: str) -> Any:
        # Recent window first for immediate read-after-write consistency (Telegram search indexing may lag)
        async for msg in client.iter_messages(entity, limit=60):
            if getattr(msg, "media", None) is not None and _extract_caption_key(msg) == physical_key:
                return msg
        async for msg in client.iter_messages(entity, search=f"{_CAPTION_KEY_PREFIX}{physical_key}", limit=25):
            if getattr(msg, "media", None) is not None and _extract_caption_key(msg) == physical_key:
                return msg
        raise ObjectNotFoundError(f"Telegram object unavailable: {physical_key}")

    async def put_object(
        self, physical_key: str, data: BinaryIO | bytes, content_length: int | None = None
    ) -> StorageObjectMeta:
        if isinstance(data, (bytes, bytearray)) and len(data) > TELEGRAM_MAX_OBJECT_BYTES:
            raise ValueError(
                f"Object size {len(data)} exceeds Telegram 2,000,000,000-byte single-object limit"
            )
        transport = self._require_ready()
        if transport is not None:
            body = data if isinstance(data, (bytes, bytearray)) else data.read()
            if len(body) > TELEGRAM_MAX_OBJECT_BYTES:
                raise ValueError(
                    f"Object size {len(body)} exceeds Telegram 2,000,000,000-byte single-object limit"
                )
            if hasattr(transport, "put_object"):
                return await transport.put_object(physical_key, bytes(body))
            raise ProviderUnavailableError("Telegram transport does not implement put_object")

        from telethon.tl.types import DocumentAttributeFilename  # type: ignore

        safe_filename = physical_key.replace("/", "__")
        digest = hashlib.sha256()
        total = 0

        with tempfile.TemporaryDirectory(prefix="stowpost-tg-") as tmpdir:
            stage_path = Path(tmpdir) / safe_filename
            with open(stage_path, "wb") as fh:
                if isinstance(data, (bytes, bytearray)):
                    raw = bytes(data)
                    fh.write(raw)
                    digest.update(raw)
                    total = len(raw)
                else:
                    while True:
                        chunk = data.read(_STAGE_CHUNK_BYTES)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > TELEGRAM_MAX_OBJECT_BYTES:
                            raise ValueError(
                                f"Object size {total} exceeds Telegram 2,000,000,000-byte single-object limit"
                            )
                        fh.write(chunk)
                        digest.update(chunk)

            sha = digest.hexdigest()
            caption = f"{_CAPTION_KEY_PREFIX}{physical_key}\nsha256:{sha}"

            client = await self._connect_live_client()
            try:
                entity = await self._resolve_entity(client)
                await client.send_file(
                    entity,
                    str(stage_path),
                    caption=caption,
                    force_document=True,
                    file_size=total,
                    attributes=[DocumentAttributeFilename(file_name=safe_filename)],
                )
                return StorageObjectMeta(physical_key=physical_key, size_bytes=total, sha256=sha, etag=sha[:32])
            except (ValueError, ProviderUnavailableError, ProviderRateLimitError):
                raise
            except Exception as exc:
                raise self._translate_error(exc) from exc
            finally:
                await client.disconnect()

    async def get_object(self, physical_key: str) -> AsyncIterator[bytes]:
        transport = self._require_ready()
        if transport is not None:
            if hasattr(transport, "get_object"):
                return await transport.get_object(physical_key)
            raise ObjectNotFoundError(f"Telegram object unavailable: {physical_key}")

        client = await self._connect_live_client()
        try:
            entity = await self._resolve_entity(client)
            msg = await self._find_message(client, entity, physical_key)
        except Exception as exc:
            await client.disconnect()
            if isinstance(exc, (ObjectNotFoundError, ProviderUnavailableError, ProviderRateLimitError)):
                raise
            raise self._translate_error(exc) from exc

        async def _stream() -> AsyncIterator[bytes]:
            try:
                async for chunk in client.iter_download(msg.media, chunk_size=_STAGE_CHUNK_BYTES):
                    yield bytes(chunk)
            except Exception as exc:
                raise self._translate_error(exc) from exc
            finally:
                await client.disconnect()

        return _stream()

    async def head_object(self, physical_key: str) -> StorageObjectMeta:
        transport = self._require_ready()
        if transport is not None:
            if hasattr(transport, "head_object"):
                return await transport.head_object(physical_key)
            raise ObjectNotFoundError(f"Telegram object unavailable: {physical_key}")

        client = await self._connect_live_client()
        try:
            entity = await self._resolve_entity(client)
            msg = await self._find_message(client, entity, physical_key)
            size = int(getattr(getattr(msg, "file", None), "size", 0) or 0)
            sha = _extract_caption_sha256(msg)
            return StorageObjectMeta(
                physical_key=physical_key,
                size_bytes=size,
                sha256=sha,
                etag=sha[:32] if sha else str(msg.id),
            )
        except (ObjectNotFoundError, ProviderUnavailableError, ProviderRateLimitError):
            raise
        except Exception as exc:
            raise self._translate_error(exc) from exc
        finally:
            await client.disconnect()

    async def delete_object(self, physical_key: str) -> None:
        transport = self._require_ready()
        if transport is not None:
            if hasattr(transport, "delete_object"):
                await transport.delete_object(physical_key)
                return
            raise ProviderUnavailableError("Telegram transport unavailable")

        client = await self._connect_live_client()
        try:
            entity = await self._resolve_entity(client)
            try:
                msg = await self._find_message(client, entity, physical_key)
            except ObjectNotFoundError:
                return
            await client.delete_messages(entity, [msg.id])
        except (ProviderUnavailableError, ProviderRateLimitError):
            raise
        except Exception as exc:
            raise self._translate_error(exc) from exc
        finally:
            await client.disconnect()

    async def copy_object(self, source_key: str, dest_key: str) -> StorageObjectMeta:
        raise UnsupportedProviderOperationError("Telegram provider does not support arbitrary server-side key copy")

    async def list_objects(self, prefix: str = "", limit: int = 1000) -> list[StorageObjectMeta]:
        transport = self._require_ready()
        if transport is not None:
            if hasattr(transport, "list_objects"):
                return await transport.list_objects(prefix, limit)
            return []

        client = await self._connect_live_client()
        results: list[StorageObjectMeta] = []
        try:
            entity = await self._resolve_entity(client)
            scan_limit = min(max(limit * 2, 100), 500)
            async for msg in client.iter_messages(entity, limit=scan_limit):
                key = _extract_caption_key(msg)
                if not key or not key.startswith(prefix) or getattr(msg, "media", None) is None:
                    continue
                sha = _extract_caption_sha256(msg)
                size = int(getattr(getattr(msg, "file", None), "size", 0) or 0)
                results.append(
                    StorageObjectMeta(
                        physical_key=key,
                        size_bytes=size,
                        sha256=sha,
                        etag=sha[:32] if sha else str(msg.id),
                    )
                )
                if len(results) >= limit:
                    break
            return results
        except (ProviderUnavailableError, ProviderRateLimitError):
            raise
        except Exception as exc:
            raise self._translate_error(exc) from exc
        finally:
            await client.disconnect()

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

        try:
            client = await self._connect_live_client()
        except ProviderRateLimitError as exc:
            return ProviderHealth("degraded", str(exc), round((time.perf_counter() - started) * 1000, 2))
        except ProviderUnavailableError as exc:
            return ProviderHealth("unavailable", str(exc), round((time.perf_counter() - started) * 1000, 2))

        try:
            me = await client.get_me()
            await self._resolve_entity(client)
            handle = f"@{me.username}" if getattr(me, "username", None) else str(getattr(me, "phone", None) or getattr(me, "id", "user"))
            return ProviderHealth(
                "healthy",
                f"Connected as {handle} -> peer {self.peer_id}",
                round((time.perf_counter() - started) * 1000, 2),
            )
        except Exception as exc:
            return ProviderHealth("unavailable", str(exc), round((time.perf_counter() - started) * 1000, 2))
        finally:
            await client.disconnect()

    async def get_usage(self) -> ProviderUsage:
        # Telegram channels/Saved Messages do not expose an upstream total byte quota.
        return ProviderUsage(used_bytes=0, available_bytes=None, object_count=0)

    async def verify_integrity(self, physical_key: str, expected_sha256: str) -> bool:
        digest = hashlib.sha256()
        stream = await self.get_object(physical_key)
        async for chunk in stream:
            digest.update(chunk)
        return digest.hexdigest() == expected_sha256.lower()
