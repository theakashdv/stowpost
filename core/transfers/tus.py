"""TUS v1.0.0 resumable upload engine with atomic offset commits, quota reservation, and crash recovery."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncIterator

from core.config import StowpostConfig
from core.metadata.db import Database, utcnow_iso
from core.permissions.auth import Actor
from core.storage.base import ObjectNotFoundError, VersionConflictError
from core.storage.service import StorageService, normalize_object_key
from providers.factory import ProviderRegistry

logger = logging.getLogger("stowpost.tus")


class TusError(Exception):
    """Base error for Tus protocol handling."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class TusOffsetConflictError(TusError):
    """Raised when PATCH Upload-Offset does not match current durable offset."""

    def __init__(self, actual_offset: int, message: str = "Upload-Offset mismatch") -> None:
        super().__init__(message, status_code=409)
        self.actual_offset = actual_offset


def parse_tus_metadata(header_value: str | None) -> dict[str, str]:
    """Decode Tus comma-separated base64 metadata pairs cleanly."""
    if not header_value or not header_value.strip():
        return {}
    out: dict[str, str] = {}
    for entry in header_value.split(","):
        part = entry.strip()
        if not part:
            continue
        if " " in part:
            k, v_b64 = part.split(" ", 1)
            key = k.strip()
            if key:
                try:
                    out[key] = base64.b64decode(v_b64.strip(), validate=True).decode("utf-8", errors="replace")
                except Exception as exc:
                    raise TusError(f"Invalid base64 Upload-Metadata for key {key!r}", status_code=400) from exc
        else:
            out[part] = ""
    return out


def _owner_id(actor: Actor) -> str:
    return actor.user_id or f"workspace-key:{actor.workspace_id}"


class TusUploadService:
    """Manages resumable Tus uploads backed by private staging files and transactional finalization."""

    def __init__(
        self,
        config: StowpostConfig,
        db: Database,
        providers: ProviderRegistry,
        storage: StorageService,
        worker=None,
    ) -> None:
        self.config = config
        self.db = db
        self.providers = providers
        self.storage = storage
        self.worker = worker
        self.staging_root = (self.config.temp_root / "tus").resolve()
        self.staging_root.mkdir(parents=True, exist_ok=True)

    def _staging_path_for(self, upload_id: str) -> Path:
        candidate = (self.staging_root / f"{upload_id}.part").resolve()
        if self.staging_root not in candidate.parents:
            raise ValueError("Staging path escapes Tus directory")
        return candidate

    def create_upload(
        self,
        *,
        actor: Actor,
        bucket_id: str,
        object_key: str,
        upload_length: int,
        mime_type: str = "application/octet-stream",
        storage_class: str | None = None,
        provider_id: str | None = None,
        expected_version_id: str | None = None,
        upload_metadata: dict[str, str] | None = None,
    ) -> dict[str, object]:
        if upload_length < 0:
            raise TusError("Upload-Length cannot be negative", status_code=400)
        if upload_length > self.config.max_upload_bytes:
            raise TusError(
                f"Upload-Length exceeds maximum configured limit ({self.config.max_upload_bytes} bytes)",
                status_code=413,
            )

        norm_key = normalize_object_key(object_key)
        upload_id = str(uuid.uuid4())
        owner = _owner_id(actor)
        staging_path = self._staging_path_for(upload_id)
        now = utcnow_iso()
        expires_at = (
            datetime.now(timezone.utc) + timedelta(seconds=self.config.ttl_incomplete_upload_sec)
        ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        with self.db.transaction() as conn:
            bucket = conn.execute(
                "SELECT * FROM buckets WHERE id = ? AND workspace_id = ?",
                (bucket_id, actor.workspace_id),
            ).fetchone()
            if not bucket:
                raise ObjectNotFoundError("Bucket not found")

            if expected_version_id is not None:
                cur_obj = conn.execute(
                    "SELECT current_version_id, is_deleted FROM objects WHERE bucket_id = ? AND object_key = ?",
                    (bucket_id, norm_key),
                ).fetchone()
                if cur_obj and not cur_obj["is_deleted"] and cur_obj["current_version_id"] != expected_version_id:
                    raise VersionConflictError("Concurrent modification: expected_version_id mismatch")

            chosen_class = storage_class or bucket["storage_class"]
            chosen_provider_id = provider_id or self.providers.resolve_for_storage_class(
                actor.workspace_id, chosen_class, bucket["default_provider_id"]
            )
            self.providers.get_provider(chosen_provider_id, actor.workspace_id)

            # Reserve upload_length against workspace + bucket quotas prior to accepting bytes
            self.storage._check_quota(conn, actor.workspace_id, bucket, upload_length)

            staging_path.parent.mkdir(parents=True, exist_ok=True)
            with open(staging_path, "wb") as fh:
                fh.flush()
            if os.name != "nt":
                os.chmod(staging_path, 0o600)

            try:
                conn.execute(
                    """
                    INSERT INTO tus_uploads
                    (id, workspace_id, user_id, bucket_id, provider_id, object_key, mime_type,
                     storage_class, expected_version_id, upload_length, upload_offset, reserved_bytes,
                     staging_path, upload_metadata_json, status, expires_at, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, 'created', ?, ?, ?)
                    """,
                    (
                        upload_id,
                        actor.workspace_id,
                        owner,
                        bucket_id,
                        chosen_provider_id,
                        norm_key,
                        mime_type or "application/octet-stream",
                        chosen_class,
                        expected_version_id,
                        upload_length,
                        upload_length,
                        str(staging_path),
                        json.dumps(upload_metadata or {}),
                        expires_at,
                        now,
                        now,
                    ),
                )
            except Exception:
                staging_path.unlink(missing_ok=True)
                raise

        return self.get_upload(upload_id, actor)

    def get_upload(self, upload_id: str, actor: Actor) -> dict[str, object]:
        now = utcnow_iso()
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM tus_uploads WHERE id = ? AND workspace_id = ?",
                (upload_id, actor.workspace_id),
            ).fetchone()
        if not row:
            raise TusError("Upload not found", status_code=404)
        if row["user_id"] != _owner_id(actor):
            raise TusError("Upload is owned by another user and cannot be inherited", status_code=403)
        if row["status"] in ("created", "uploading") and row["expires_at"] <= now:
            Path(str(row["staging_path"])).unlink(missing_ok=True)
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE tus_uploads SET status = 'expired', reserved_bytes = 0, updated_at = ? WHERE id = ?",
                    (now, upload_id),
                )
            raise TusError("Upload expired", status_code=410)
        if row["status"] in ("aborted", "expired"):
            raise TusError(f"Upload is {row['status']}", status_code=410)

        out = dict(row)
        out["upload_metadata"] = json.loads(out.pop("upload_metadata_json") or "{}")
        return out

    async def append_chunk(
        self,
        *,
        upload_id: str,
        actor: Actor,
        expected_offset: int,
        chunk_stream: AsyncIterator[bytes],
    ) -> dict[str, object]:
        info = self.get_upload(upload_id, actor)
        upload_length = int(info["upload_length"])
        current_offset = int(info["upload_offset"])
        status = str(info["status"])

        if status == "completed":
            if expected_offset == upload_length:
                return info
            raise TusOffsetConflictError(upload_length, "Upload already completed")
        if status == "finalizing":
            raise TusOffsetConflictError(current_offset, "Upload finalization currently in progress")
        if expected_offset != current_offset:
            raise TusOffsetConflictError(
                current_offset,
                f"Expected Upload-Offset {current_offset}, got {expected_offset}",
            )

        staging_path = Path(str(info["staging_path"]))
        if not staging_path.is_file():
            raise TusError("Staging file missing; upload must be recreated", status_code=404)

        written = 0

        def _prepare_file() -> object:
            fh = open(staging_path, "r+b")
            fh.seek(0, os.SEEK_END)
            actual_size = fh.tell()
            if actual_size != expected_offset:
                fh.truncate(expected_offset)
                fh.seek(expected_offset)
            return fh

        fh = await asyncio.to_thread(_prepare_file)
        try:
            async for chunk in chunk_stream:
                if not chunk:
                    continue
                if expected_offset + written + len(chunk) > upload_length:
                    raise TusError("Uploaded bytes exceed declared Upload-Length", status_code=413)
                await asyncio.to_thread(fh.write, chunk)
                written += len(chunk)
            await asyncio.to_thread(fh.flush)
            await asyncio.to_thread(os.fsync, fh.fileno())
        except TusError:
            raise
        except Exception as exc:
            # Flush & preserve whatever contiguous bytes landed cleanly on disk prior to disconnect
            if written > 0:
                try:
                    await asyncio.to_thread(fh.flush)
                    await asyncio.to_thread(os.fsync, fh.fileno())
                    partial_offset = expected_offset + written
                    with self.db.transaction() as conn:
                        conn.execute(
                            """
                            UPDATE tus_uploads
                            SET upload_offset = ?, status = 'uploading', updated_at = ?
                            WHERE id = ? AND workspace_id = ? AND upload_offset = ? AND status IN ('created', 'uploading')
                            """,
                            (partial_offset, utcnow_iso(), upload_id, actor.workspace_id, expected_offset),
                        )
                except Exception as save_exc:
                    logger.warning("Failed persisting partial disconnect progress for %s: %s", upload_id, save_exc)
            raise TusError(f"Chunk transfer interrupted: {exc}", status_code=499) from exc
        finally:
            await asyncio.to_thread(fh.close)

        new_offset = expected_offset + written
        now = utcnow_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE tus_uploads
                SET upload_offset = ?, status = 'uploading', updated_at = ?
                WHERE id = ? AND workspace_id = ? AND upload_offset = ? AND status IN ('created', 'uploading')
                """,
                (new_offset, now, upload_id, actor.workspace_id, expected_offset),
            )
            if cur.rowcount != 1:
                actual = conn.execute("SELECT upload_offset FROM tus_uploads WHERE id = ?", (upload_id,)).fetchone()
                raise TusOffsetConflictError(int(actual["upload_offset"]) if actual else current_offset)

        if new_offset == upload_length:
            return await self.finalize_upload(upload_id, actor)
        return self.get_upload(upload_id, actor)

    async def finalize_upload(self, upload_id: str, actor: Actor) -> dict[str, object]:
        now = utcnow_iso()
        owner = _owner_id(actor)
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM tus_uploads WHERE id = ? AND workspace_id = ?",
                (upload_id, actor.workspace_id),
            ).fetchone()
            if not row:
                raise TusError("Upload not found", status_code=404)
            if row["user_id"] != owner:
                raise TusError("Upload belongs to another user", status_code=403)
            if row["status"] == "completed":
                out = dict(row)
                out["upload_metadata"] = json.loads(out.pop("upload_metadata_json") or "{}")
                return out
            if int(row["upload_offset"]) != int(row["upload_length"]):
                raise TusOffsetConflictError(int(row["upload_offset"]), "Upload incomplete")

            claim = conn.execute(
                """
                UPDATE tus_uploads SET status = 'finalizing', updated_at = ?
                WHERE id = ? AND workspace_id = ? AND status IN ('created', 'uploading')
                """,
                (now, upload_id, actor.workspace_id),
            )
            if claim.rowcount != 1:
                refreshed = conn.execute("SELECT * FROM tus_uploads WHERE id = ?", (upload_id,)).fetchone()
                if refreshed and refreshed["status"] == "completed":
                    out = dict(refreshed)
                    out["upload_metadata"] = json.loads(out.pop("upload_metadata_json") or "{}")
                    return out
                raise TusOffsetConflictError(int(row["upload_offset"]), "Upload already finalizing")

        staging_path = Path(str(row["staging_path"]))
        if not staging_path.is_file():
            raise TusError("Staging file missing at finalization", status_code=404)

        try:
            with open(staging_path, "rb") as staged_fh:
                record = await self.storage.put_object(
                    workspace_id=actor.workspace_id,
                    bucket_id=str(row["bucket_id"]),
                    object_key=str(row["object_key"]),
                    data=staged_fh,
                    mime_type=str(row["mime_type"]),
                    storage_class=str(row["storage_class"]),
                    provider_id=str(row["provider_id"]),
                    expected_version_id=row["expected_version_id"],
                    release_tus_upload_id=upload_id,
                    release_reserved_bytes=int(row["reserved_bytes"]),
                )
        except Exception:
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE tus_uploads SET status = 'uploading', updated_at = ? WHERE id = ? AND status = 'finalizing'",
                    (utcnow_iso(), upload_id),
                )
            raise

        staging_path.unlink(missing_ok=True)
        if self.worker is not None:
            self.worker.enqueue(
                actor.workspace_id,
                "verify_object",
                {"object_id": str(record["id"]), "version_id": str(record["current_version_id"])},
                idempotency_key=f"verify:{actor.workspace_id}:{record['id']}:{record['current_version_id']}",
            )
        final_info = self.get_upload(upload_id, actor)
        final_info["object"] = record
        return final_info

    def abort_upload(self, upload_id: str, actor: Actor) -> None:
        info = self.get_upload(upload_id, actor)
        Path(str(info["staging_path"])).unlink(missing_ok=True)
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE tus_uploads SET status = 'aborted', reserved_bytes = 0, updated_at = ? WHERE id = ? AND workspace_id = ?",
                (utcnow_iso(), upload_id, actor.workspace_id),
            )
