"""Local filesystem storage provider with atomic staging, range streaming, and SHA-256 verification."""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import AsyncIterator, BinaryIO

from core.storage.base import (
    ObjectNotFoundError,
    ProviderCapabilities,
    ProviderHealth,
    ProviderUsage,
    StorageObjectMeta,
    StorageProvider,
)

CHUNK_SIZE = 65536


def _safe_relative_key(key: str) -> Path:
    cleaned = key.strip().lstrip("/")
    if not cleaned:
        raise ValueError("Object key cannot be empty")
    parts = [p for p in cleaned.replace("\\", "/").split("/") if p]
    if not parts or any(p in (".", "..") or "\x00" in p for p in parts):
        raise ValueError(f"Unsafe object key: {key!r}")
    return Path(*parts)


class LocalStorageProvider(StorageProvider):
    """Streaming, atomic local-filesystem backend."""

    CAPABILITIES = ProviderCapabilities(
        supports_range_read=True,
        supports_multipart_upload=True,
        supports_server_copy=True,
        supports_public_serving=True,
        supports_versioning=True,
        supports_deletion=True,
        max_object_bytes=None,
        provider_kind="local",
    )

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self.objects_dir = self.root_dir / "objects"
        self.multipart_dir = self.root_dir / "multipart"
        self.objects_dir.mkdir(parents=True, exist_ok=True)
        self.multipart_dir.mkdir(parents=True, exist_ok=True)
        self.capabilities = self.CAPABILITIES

    def resolve_path(self, physical_key: str) -> Path:
        rel = _safe_relative_key(physical_key)
        target = (self.objects_dir / rel).resolve()
        if target != self.objects_dir and self.objects_dir not in target.parents:
            raise ValueError("Path escapes storage root")
        return target

    async def put_object(
        self, physical_key: str, data: BinaryIO | bytes, content_length: int | None = None
    ) -> StorageObjectMeta:
        target = self.resolve_path(physical_key)

        def _write() -> StorageObjectMeta:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = target.parent / f".tmp-{uuid.uuid4().hex}"
            digest = hashlib.sha256()
            total = 0
            try:
                with open(tmp_path, "wb") as fh:
                    if isinstance(data, (bytes, bytearray)):
                        fh.write(data)
                        digest.update(data)
                        total = len(data)
                    else:
                        while True:
                            chunk = data.read(CHUNK_SIZE)
                            if not chunk:
                                break
                            fh.write(chunk)
                            digest.update(chunk)
                            total += len(chunk)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_path, target)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
            sha = digest.hexdigest()
            return StorageObjectMeta(physical_key=physical_key, size_bytes=total, sha256=sha, etag=sha[:32])

        return await asyncio.to_thread(_write)

    async def get_object(self, physical_key: str) -> AsyncIterator[bytes]:
        target = self.resolve_path(physical_key)
        if not target.is_file():
            raise ObjectNotFoundError(f"Object not found: {physical_key}")

        async def _stream() -> AsyncIterator[bytes]:
            fh = await asyncio.to_thread(open, target, "rb")
            try:
                while True:
                    chunk = await asyncio.to_thread(fh.read, CHUNK_SIZE)
                    if not chunk:
                        break
                    yield chunk
            finally:
                await asyncio.to_thread(fh.close)

        return _stream()

    async def head_object(self, physical_key: str) -> StorageObjectMeta:
        target = self.resolve_path(physical_key)
        if not target.is_file():
            raise ObjectNotFoundError(f"Object not found: {physical_key}")
        stat = target.stat()
        return StorageObjectMeta(
            physical_key=physical_key,
            size_bytes=stat.st_size,
            sha256=None,
            etag=f"{stat.st_size:x}-{int(stat.st_mtime_ns):x}",
        )

    async def delete_object(self, physical_key: str) -> None:
        target = self.resolve_path(physical_key)
        if target.is_file():
            await asyncio.to_thread(target.unlink)

    async def copy_object(self, source_key: str, dest_key: str) -> StorageObjectMeta:
        src = self.resolve_path(source_key)
        dst = self.resolve_path(dest_key)
        if not src.is_file():
            raise ObjectNotFoundError(f"Source object not found: {source_key}")

        def _copy() -> StorageObjectMeta:
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.parent / f".tmp-{uuid.uuid4().hex}"
            digest = hashlib.sha256()
            total = 0
            try:
                with open(src, "rb") as rfh, open(tmp, "wb") as wfh:
                    while True:
                        chunk = rfh.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        wfh.write(chunk)
                        digest.update(chunk)
                        total += len(chunk)
                    wfh.flush()
                    os.fsync(wfh.fileno())
                os.replace(tmp, dst)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise
            sha = digest.hexdigest()
            return StorageObjectMeta(physical_key=dest_key, size_bytes=total, sha256=sha, etag=sha[:32])

        return await asyncio.to_thread(_copy)

    async def list_objects(self, prefix: str = "", limit: int = 1000) -> list[StorageObjectMeta]:
        def _scan() -> list[StorageObjectMeta]:
            results: list[StorageObjectMeta] = []
            norm_prefix = prefix.strip().lstrip("/")
            for path in sorted(self.objects_dir.rglob("*")):
                if not path.is_file() or path.name.startswith(".tmp-"):
                    continue
                rel = path.relative_to(self.objects_dir).as_posix()
                if norm_prefix and not rel.startswith(norm_prefix):
                    continue
                stat = path.stat()
                results.append(
                    StorageObjectMeta(
                        physical_key=rel,
                        size_bytes=stat.st_size,
                        sha256=None,
                        etag=f"{stat.st_size:x}-{int(stat.st_mtime_ns):x}",
                    )
                )
                if len(results) >= limit:
                    break
            return results

        return await asyncio.to_thread(_scan)

    async def read_range(self, physical_key: str, start: int, end_inclusive: int) -> AsyncIterator[bytes]:
        target = self.resolve_path(physical_key)
        if not target.is_file():
            raise ObjectNotFoundError(f"Object not found: {physical_key}")
        size = target.stat().st_size
        if start < 0 or end_inclusive < start or end_inclusive >= size:
            raise ValueError(f"Range [{start}, {end_inclusive}] invalid for size {size}")

        async def _stream_range() -> AsyncIterator[bytes]:
            remaining = end_inclusive - start + 1
            with open(target, "rb") as fh:
                fh.seek(start)
                while remaining > 0:
                    chunk = await asyncio.to_thread(fh.read, min(CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        return _stream_range()

    async def initiate_multipart_upload(self, physical_key: str) -> str:
        upload_id = uuid.uuid4().hex
        upload_dir = self.multipart_dir / upload_id
        upload_dir.mkdir(parents=True, exist_ok=True)
        return upload_id

    async def upload_part(self, physical_key: str, upload_id: str, part_number: int, data: bytes) -> StorageObjectMeta:
        upload_dir = (self.multipart_dir / upload_id).resolve()
        if self.multipart_dir not in upload_dir.parents or not upload_dir.is_dir():
            raise ValueError("Invalid multipart upload ID")
        part_path = upload_dir / f"part-{part_number:06d}"

        def _write_part() -> StorageObjectMeta:
            tmp = upload_dir / f".tmp-part-{part_number:06d}-{uuid.uuid4().hex}"
            tmp.write_bytes(data)
            os.replace(tmp, part_path)
            sha = hashlib.sha256(data).hexdigest()
            return StorageObjectMeta(physical_key=str(part_path), size_bytes=len(data), sha256=sha, etag=sha[:32])

        return await asyncio.to_thread(_write_part)

    async def complete_multipart_upload(
        self, physical_key: str, upload_id: str, parts: list[tuple[int, str]]
    ) -> StorageObjectMeta:
        upload_dir = (self.multipart_dir / upload_id).resolve()
        if self.multipart_dir not in upload_dir.parents or not upload_dir.is_dir():
            raise ValueError("Invalid multipart upload ID")
        target = self.resolve_path(physical_key)

        def _assemble() -> StorageObjectMeta:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.parent / f".tmp-{uuid.uuid4().hex}"
            digest = hashlib.sha256()
            total = 0
            try:
                with open(tmp, "wb") as out:
                    for part_num, expected_etag in sorted(parts, key=lambda x: x[0]):
                        part_file = upload_dir / f"part-{part_num:06d}"
                        if not part_file.is_file():
                            raise ObjectNotFoundError(f"Missing multipart part {part_num}")
                        part_hash = hashlib.sha256()
                        with open(part_file, "rb") as pfh:
                            while True:
                                chunk = pfh.read(CHUNK_SIZE)
                                if not chunk:
                                    break
                                out.write(chunk)
                                digest.update(chunk)
                                part_hash.update(chunk)
                                total += len(chunk)
                        if expected_etag and not part_hash.hexdigest().startswith(expected_etag.strip('"')):
                            raise ValueError(f"ETag mismatch for part {part_num}")
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(tmp, target)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise
            finally:
                shutil.rmtree(upload_dir, ignore_errors=True)
            sha = digest.hexdigest()
            return StorageObjectMeta(physical_key=physical_key, size_bytes=total, sha256=sha, etag=sha[:32])

        return await asyncio.to_thread(_assemble)

    async def abort_multipart_upload(self, physical_key: str, upload_id: str) -> None:
        upload_dir = (self.multipart_dir / upload_id).resolve()
        if self.multipart_dir in upload_dir.parents and upload_dir.exists():
            await asyncio.to_thread(shutil.rmtree, upload_dir, True)

    async def check_health(self) -> ProviderHealth:
        started = time.perf_counter()
        try:
            self.objects_dir.mkdir(parents=True, exist_ok=True)
            probe = self.objects_dir / f".health-{uuid.uuid4().hex}"
            probe.write_bytes(b"ok")
            probe.unlink()
            return ProviderHealth("healthy", "local filesystem writable", round((time.perf_counter() - started) * 1000, 2))
        except Exception as exc:
            return ProviderHealth("unavailable", str(exc), round((time.perf_counter() - started) * 1000, 2))

    async def get_usage(self) -> ProviderUsage:
        def _measure() -> ProviderUsage:
            used = 0
            count = 0
            for path in self.objects_dir.rglob("*"):
                if path.is_file() and not path.name.startswith(".tmp-"):
                    used += path.stat().st_size
                    count += 1
            disk = shutil.disk_usage(self.objects_dir)
            return ProviderUsage(used_bytes=used, available_bytes=disk.free, object_count=count)

        return await asyncio.to_thread(_measure)

    async def verify_integrity(self, physical_key: str, expected_sha256: str) -> bool:
        target = self.resolve_path(physical_key)
        if not target.is_file():
            return False

        def _hash() -> bool:
            digest = hashlib.sha256()
            with open(target, "rb") as fh:
                while True:
                    chunk = fh.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    digest.update(chunk)
            return digest.hexdigest() == expected_sha256.lower()

        return await asyncio.to_thread(_hash)
