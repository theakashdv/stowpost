"""Core logical object, bucket, versioning, streaming migration, quota, and tenant-scoped deduplication service."""

from __future__ import annotations

import json
import mimetypes
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from typing import BinaryIO

from core.config import StowpostConfig
from core.metadata.db import Database, utcnow_iso
from core.storage.base import (
    ObjectNotFoundError,
    ProviderUnavailableError,
    StorageClass,
    UnsupportedProviderOperationError,
    VersionConflictError,
)
from providers.factory import ProviderRegistry


def normalize_object_key(key: str) -> str:
    cleaned = key.strip().lstrip("/")
    if not cleaned:
        raise ValueError("Object key cannot be empty")
    parts = [p for p in cleaned.replace("\\", "/").split("/") if p]
    if not parts or any(p in (".", "..") or "\x00" in p for p in parts):
        raise ValueError(f"Unsafe object key: {key!r}")
    return "/".join(parts)


class StorageService:
    """Manages buckets, logical objects, versions, replicas, tenant-scoped dedup, and provider migration."""

    def __init__(self, config: StowpostConfig, db: Database, providers: ProviderRegistry) -> None:
        self.config = config
        self.db = db
        self.providers = providers

    def create_project(self, workspace_id: str, name: str, slug: str, description: str = "") -> dict[str, object]:
        pid = str(uuid.uuid4())
        now = utcnow_iso()
        clean_slug = slug.strip().lower()
        if not clean_slug or "/" in clean_slug or " " in clean_slug:
            raise ValueError("Project slug must be lowercase URL-safe text without spaces or slashes")
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO projects (id, workspace_id, slug, name, description, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (pid, workspace_id, clean_slug, name.strip(), description, now, now),
            )
        return {"id": pid, "workspace_id": workspace_id, "slug": clean_slug, "name": name.strip(), "description": description, "created_at": now}

    def create_bucket(
        self,
        *,
        workspace_id: str,
        project_id: str,
        name: str,
        visibility: str = "private",
        storage_class: str = StorageClass.WARM.value,
        default_provider_id: str | None = None,
        quota_bytes: int | None = None,
        versioning_enabled: bool = True,
    ) -> dict[str, object]:
        clean_name = name.strip().lower()
        if not clean_name or "/" in clean_name or " " in clean_name:
            raise ValueError("Bucket name must be lowercase URL-safe text")
        if visibility not in ("public", "private"):
            raise ValueError("Bucket visibility must be 'public' or 'private'")
        StorageClass(storage_class)
        now = utcnow_iso()
        bid = str(uuid.uuid4())

        with self.db.transaction() as conn:
            proj = conn.execute(
                "SELECT id FROM projects WHERE id = ? AND workspace_id = ?", (project_id, workspace_id)
            ).fetchone()
            if not proj:
                raise ValueError("Project not found in workspace")

            provider_id = default_provider_id
            if not provider_id:
                prow = conn.execute(
                    "SELECT id FROM storage_providers WHERE workspace_id = ? AND is_enabled = 1 ORDER BY created_at ASC LIMIT 1",
                    (workspace_id,),
                ).fetchone()
                if not prow:
                    raise ProviderUnavailableError("No enabled storage provider in workspace")
                provider_id = prow["id"]
            else:
                prow = conn.execute(
                    "SELECT id FROM storage_providers WHERE id = ? AND workspace_id = ?",
                    (provider_id, workspace_id),
                ).fetchone()
                if not prow:
                    raise ValueError("Selected provider not found in workspace")

            conn.execute(
                """
                INSERT INTO buckets
                (id, workspace_id, project_id, name, visibility, storage_class, default_provider_id, versioning_enabled, quota_bytes, lifecycle_days, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (bid, workspace_id, project_id, clean_name, visibility, storage_class, provider_id, int(versioning_enabled), quota_bytes, now, now),
            )
        return {
            "id": bid,
            "workspace_id": workspace_id,
            "project_id": project_id,
            "name": clean_name,
            "visibility": visibility,
            "storage_class": storage_class,
            "default_provider_id": provider_id,
            "versioning_enabled": versioning_enabled,
            "quota_bytes": quota_bytes,
            "created_at": now,
        }

    def _check_quota(
        self,
        conn,
        workspace_id: str,
        bucket_row,
        delta_bytes: int,
        *,
        exclude_reserved_bytes: int = 0,
    ) -> None:
        reserved_ws_row = conn.execute(
            """
            SELECT COALESCE(SUM(reserved_bytes), 0) AS total
            FROM tus_uploads
            WHERE workspace_id = ? AND status IN ('created', 'uploading', 'finalizing')
            """,
            (workspace_id,),
        ).fetchone()
        active_ws_reserved = max(0, int(reserved_ws_row["total"]) - max(0, int(exclude_reserved_bytes)))
        ws = conn.execute("SELECT quota_bytes, used_bytes FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
        if ws and ws["used_bytes"] + active_ws_reserved + delta_bytes > ws["quota_bytes"]:
            raise ValueError("Workspace storage quota exceeded")
        if delta_bytes <= 0:
            return
        if bucket_row["quota_bytes"] is not None:
            b_used = conn.execute(
                "SELECT COALESCE(SUM(size_bytes), 0) AS total FROM objects WHERE bucket_id = ? AND is_deleted = 0",
                (bucket_row["id"],),
            ).fetchone()["total"]
            reserved_b_row = conn.execute(
                """
                SELECT COALESCE(SUM(reserved_bytes), 0) AS total
                FROM tus_uploads
                WHERE bucket_id = ? AND status IN ('created', 'uploading', 'finalizing')
                """,
                (bucket_row["id"],),
            ).fetchone()
            active_b_reserved = max(0, int(reserved_b_row["total"]) - max(0, int(exclude_reserved_bytes)))
            if b_used + active_b_reserved + delta_bytes > bucket_row["quota_bytes"]:
                raise ValueError("Bucket storage quota exceeded")

    async def put_object(
        self,
        *,
        workspace_id: str,
        bucket_id: str,
        object_key: str,
        data: BinaryIO | bytes,
        mime_type: str | None = None,
        storage_class: str | None = None,
        provider_id: str | None = None,
        ttl_seconds: int | None = None,
        temp_category: str | None = None,
        metadata: dict[str, object] | None = None,
        deduplicate: bool = True,
        expected_version_id: str | None = None,
        release_tus_upload_id: str | None = None,
        release_reserved_bytes: int = 0,
    ) -> dict[str, object]:
        norm_key = normalize_object_key(object_key)
        with self.db.read() as conn:
            bucket = conn.execute(
                "SELECT * FROM buckets WHERE id = ? AND workspace_id = ?", (bucket_id, workspace_id)
            ).fetchone()
            if not bucket:
                raise ObjectNotFoundError("Bucket not found")
            if expected_version_id is not None:
                cur_obj = conn.execute(
                    "SELECT current_version_id, is_deleted FROM objects WHERE bucket_id = ? AND object_key = ?",
                    (bucket_id, norm_key),
                ).fetchone()
                if cur_obj and not cur_obj["is_deleted"] and cur_obj["current_version_id"] != expected_version_id:
                    raise VersionConflictError("Concurrent replacement detected: expected_version_id mismatch")

        chosen_class = storage_class or bucket["storage_class"]
        StorageClass(chosen_class)
        if provider_id:
            chosen_provider_id = provider_id
        elif storage_class and storage_class != bucket["storage_class"]:
            chosen_provider_id = self.providers.resolve_for_storage_class(
                workspace_id, chosen_class, bucket["default_provider_id"]
            )
        else:
            chosen_provider_id = bucket["default_provider_id"]
        provider = self.providers.get_provider(chosen_provider_id, workspace_id)

        object_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        physical_key = f"{bucket_id[:8]}/{object_id[:12]}/{version_id[:8]}.blob"

        meta = await provider.put_object(physical_key, data)
        if meta.size_bytes > self.config.max_upload_bytes:
            await provider.delete_object(physical_key)
            raise ValueError(f"Object exceeds maximum configured upload limit ({self.config.max_upload_bytes} bytes)")

        guessed_mime = mime_type or mimetypes.guess_type(norm_key)[0] or "application/octet-stream"
        now = utcnow_iso()
        expires_at = (
            (datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            if ttl_seconds and ttl_seconds > 0
            else None
        )

        duplicate_blob_cleanup = False
        final_physical_key = physical_key

        try:
            with self.db.transaction() as conn:
                existing = conn.execute(
                    "SELECT id, current_version_id, size_bytes, is_deleted FROM objects WHERE bucket_id = ? AND object_key = ?",
                    (bucket_id, norm_key),
                ).fetchone()

                if expected_version_id is not None and existing and not existing["is_deleted"]:
                    if existing["current_version_id"] != expected_version_id:
                        raise VersionConflictError("Concurrent replacement detected: expected_version_id mismatch")

                prev_active_size = int(existing["size_bytes"]) if (existing and not existing["is_deleted"]) else 0
                delta = meta.size_bytes - prev_active_size
                self._check_quota(
                    conn,
                    workspace_id,
                    bucket,
                    delta,
                    exclude_reserved_bytes=release_reserved_bytes,
                )

                # Tenant-scoped content-addressed deduplication (never crosses workspace_id)
                if deduplicate and meta.sha256 and meta.size_bytes > 0:
                    blob = conn.execute(
                        "SELECT id, physical_key FROM content_blobs WHERE workspace_id = ? AND provider_id = ? AND sha256 = ?",
                        (workspace_id, chosen_provider_id, meta.sha256),
                    ).fetchone()
                    if blob:
                        final_physical_key = blob["physical_key"]
                        conn.execute(
                            "UPDATE content_blobs SET ref_count = ref_count + 1 WHERE id = ?",
                            (blob["id"],),
                        )
                        duplicate_blob_cleanup = True
                    else:
                        conn.execute(
                            """
                            INSERT INTO content_blobs (id, workspace_id, provider_id, sha256, physical_key, size_bytes, ref_count, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                            """,
                            (str(uuid.uuid4()), workspace_id, chosen_provider_id, meta.sha256, physical_key, meta.size_bytes, now),
                        )

                if existing:
                    object_id = existing["id"]
                    ver_row = conn.execute(
                        "SELECT COALESCE(MAX(version_number), 0) AS max_v FROM object_versions WHERE object_id = ?",
                        (object_id,),
                    ).fetchone()
                    version_num = int(ver_row["max_v"]) + 1
                    conn.execute("UPDATE object_versions SET is_current = 0 WHERE object_id = ?", (object_id,))
                    conn.execute(
                        """
                        UPDATE objects SET current_version_id = ?, mime_type = ?, size_bytes = ?, sha256 = ?, etag = ?,
                            storage_class = ?, availability_state = 'available', metadata_json = ?, is_deleted = 0,
                            deleted_at = NULL, expires_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            version_id,
                            guessed_mime,
                            meta.size_bytes,
                            meta.sha256 or "",
                            meta.etag or "",
                            chosen_class,
                            json.dumps(metadata or {}),
                            expires_at,
                            now,
                            object_id,
                        ),
                    )
                    conn.execute(
                        "UPDATE workspaces SET used_bytes = MAX(0, used_bytes + ?), updated_at = ? WHERE id = ?",
                        (delta, now, workspace_id),
                    )
                    conn.execute("DELETE FROM objects_fts WHERE object_id = ?", (object_id,))
                    conn.execute(
                        "INSERT INTO objects_fts (object_id, bucket_id, object_key, mime_type) VALUES (?, ?, ?, ?)",
                        (object_id, bucket_id, norm_key, guessed_mime),
                    )
                else:
                    version_num = 1
                    conn.execute(
                        """
                        INSERT INTO objects
                        (id, workspace_id, project_id, bucket_id, object_key, current_version_id, mime_type, size_bytes,
                         sha256, etag, storage_class, availability_state, metadata_json, is_deleted, deleted_at, expires_at, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'available', ?, 0, NULL, ?, ?, ?)
                        """,
                        (
                            object_id,
                            workspace_id,
                            bucket["project_id"],
                            bucket_id,
                            norm_key,
                            version_id,
                            guessed_mime,
                            meta.size_bytes,
                            meta.sha256 or "",
                            meta.etag or "",
                            chosen_class,
                            json.dumps(metadata or {}),
                            expires_at,
                            now,
                            now,
                        ),
                    )
                    conn.execute(
                        "UPDATE workspaces SET used_bytes = used_bytes + ?, updated_at = ? WHERE id = ?",
                        (meta.size_bytes, now, workspace_id),
                    )
                    conn.execute(
                        "INSERT INTO objects_fts (object_id, bucket_id, object_key, mime_type) VALUES (?, ?, ?, ?)",
                        (object_id, bucket_id, norm_key, guessed_mime),
                    )

                conn.execute(
                    """
                    INSERT INTO object_versions (id, object_id, version_number, size_bytes, sha256, etag, mime_type, is_current, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (version_id, object_id, version_num, meta.size_bytes, meta.sha256 or "", meta.etag or "", guessed_mime, now),
                )
                conn.execute(
                    """
                    INSERT INTO object_locations
                    (id, object_id, version_id, provider_id, physical_key, replica_role, status, size_bytes, sha256, verified_at, created_at)
                    VALUES (?, ?, ?, ?, ?, 'primary', 'active', ?, ?, ?, ?)
                    """,
                    (str(uuid.uuid4()), object_id, version_id, chosen_provider_id, final_physical_key, meta.size_bytes, meta.sha256 or "", now, now),
                )

                if expires_at is not None:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO temporary_objects
                        (id, workspace_id, object_id, category, ttl_seconds, expires_at, expired_locked, cleaned_at, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, 0, NULL, ?)
                        """,
                        (str(uuid.uuid4()), workspace_id, object_id, temp_category or "temporary_upload", ttl_seconds, expires_at, now),
                    )
                if release_tus_upload_id:
                    conn.execute(
                        """
                        UPDATE tus_uploads
                        SET status = 'completed', reserved_bytes = 0,
                            finalized_object_id = ?, finalized_version_id = ?, finalized_sha256 = ?, updated_at = ?
                        WHERE id = ? AND workspace_id = ?
                        """,
                        (object_id, version_id, meta.sha256 or "", now, release_tus_upload_id, workspace_id),
                    )
        except Exception:
            await provider.delete_object(physical_key)
            raise

        if duplicate_blob_cleanup and final_physical_key != physical_key:
            await provider.delete_object(physical_key)

        return self.get_object_record(object_id, workspace_id)

    def get_object_record(self, object_id: str, workspace_id: str | None = None, include_deleted: bool = False) -> dict[str, object]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM objects WHERE id = ?", (object_id,)).fetchone()
            if not row or (workspace_id and row["workspace_id"] != workspace_id):
                raise ObjectNotFoundError("Object not found")
            if row["is_deleted"] and not include_deleted:
                raise ObjectNotFoundError("Object has been deleted")
            if row["expires_at"] and row["expires_at"] <= utcnow_iso():
                raise ObjectNotFoundError("Temporary object has expired")
            locations = [
                dict(loc)
                for loc in conn.execute(
                    "SELECT id, provider_id, physical_key, replica_role, status, size_bytes, sha256, verified_at FROM object_locations WHERE object_id = ? AND version_id = ? AND status = 'active'",
                    (object_id, row["current_version_id"]),
                ).fetchall()
            ]
        out = dict(row)
        out["metadata"] = json.loads(out.pop("metadata_json") or "{}")
        out["locations"] = locations
        return out

    async def open_object_stream(
        self, object_id: str, workspace_id: str | None = None, byte_range: tuple[int, int] | None = None
    ):
        record = self.get_object_record(object_id, workspace_id)
        for loc in record["locations"]:
            try:
                provider = self.providers.get_provider(loc["provider_id"], workspace_id=str(record["workspace_id"]))
                if byte_range is not None:
                    if not provider.capabilities.supports_range_read:
                        raise UnsupportedProviderOperationError("Provider does not support range reads")
                    stream = await provider.read_range(loc["physical_key"], byte_range[0], byte_range[1])
                else:
                    stream = await provider.get_object(loc["physical_key"])
                return record, stream
            except (ProviderUnavailableError, ObjectNotFoundError):
                continue
        raise ProviderUnavailableError("All physical replicas for this object are currently unavailable")

    async def migrate_object_provider(
        self, *, workspace_id: str, object_id: str, target_provider_id: str, keep_source: bool = False
    ) -> dict[str, object]:
        record = self.get_object_record(object_id, workspace_id)
        if not record["locations"]:
            raise ProviderUnavailableError("No active source replica found")
        src_loc = record["locations"][0]
        if src_loc["provider_id"] == target_provider_id:
            return record

        src_provider = self.providers.get_provider(src_loc["provider_id"], workspace_id)
        dst_provider = self.providers.get_provider(target_provider_id, workspace_id)
        new_physical_key = f"{record['bucket_id'][:8]}/{object_id[:12]}/{record['current_version_id'][:8]}.blob"

        stream = await src_provider.get_object(src_loc["physical_key"])
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stage:
            async for chunk in stream:
                stage.write(chunk)
            stage.seek(0)
            dst_meta = await dst_provider.put_object(new_physical_key, stage)

        if record["sha256"] and dst_meta.sha256 and dst_meta.sha256 != record["sha256"]:
            await dst_provider.delete_object(new_physical_key)
            raise ValueError("Integrity check failed during provider migration")

        now = utcnow_iso()
        should_delete_src = False
        with self.db.transaction() as conn:
            if not keep_source:
                conn.execute("UPDATE object_locations SET status = 'stale' WHERE id = ?", (src_loc["id"],))
                # Decrement content_blobs ref_count before physically deleting source blob
                blob = conn.execute(
                    "SELECT id, ref_count FROM content_blobs WHERE workspace_id = ? AND provider_id = ? AND physical_key = ?",
                    (workspace_id, src_loc["provider_id"], src_loc["physical_key"]),
                ).fetchone()
                if blob:
                    if blob["ref_count"] <= 1:
                        conn.execute("DELETE FROM content_blobs WHERE id = ?", (blob["id"],))
                        should_delete_src = True
                    else:
                        conn.execute("UPDATE content_blobs SET ref_count = ref_count - 1 WHERE id = ?", (blob["id"],))
                else:
                    should_delete_src = True

            conn.execute(
                """
                INSERT INTO object_locations
                (id, object_id, version_id, provider_id, physical_key, replica_role, status, size_bytes, sha256, verified_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    object_id,
                    record["current_version_id"],
                    target_provider_id,
                    new_physical_key,
                    "primary" if not keep_source else "replica",
                    dst_meta.size_bytes,
                    dst_meta.sha256 or record["sha256"],
                    now,
                    now,
                ),
            )
        if should_delete_src:
            await src_provider.delete_object(src_loc["physical_key"])
        return self.get_object_record(object_id, workspace_id)

    def soft_delete_object(self, workspace_id: str, object_id: str) -> None:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT id, size_bytes, is_deleted FROM objects WHERE id = ? AND workspace_id = ?",
                (object_id, workspace_id),
            ).fetchone()
            if not row or row["is_deleted"]:
                raise ObjectNotFoundError("Object not found")
            conn.execute(
                "UPDATE objects SET is_deleted = 1, availability_state = 'deleted', deleted_at = ?, updated_at = ? WHERE id = ?",
                (now, now, object_id),
            )
            conn.execute(
                "UPDATE workspaces SET used_bytes = MAX(0, used_bytes - ?), updated_at = ? WHERE id = ?",
                (row["size_bytes"], now, workspace_id),
            )

    def restore_object(self, workspace_id: str, object_id: str) -> dict[str, object]:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT id, bucket_id, size_bytes, is_deleted FROM objects WHERE id = ? AND workspace_id = ?",
                (object_id, workspace_id),
            ).fetchone()
            if not row or not row["is_deleted"]:
                raise ObjectNotFoundError("Deleted object not found")
            bucket = conn.execute("SELECT * FROM buckets WHERE id = ?", (row["bucket_id"],)).fetchone()
            self._check_quota(conn, workspace_id, bucket, int(row["size_bytes"]))
            conn.execute(
                "UPDATE objects SET is_deleted = 0, availability_state = 'available', deleted_at = NULL, updated_at = ? WHERE id = ?",
                (now, object_id),
            )
            conn.execute(
                "UPDATE workspaces SET used_bytes = used_bytes + ?, updated_at = ? WHERE id = ?",
                (row["size_bytes"], now, workspace_id),
            )
        return self.get_object_record(object_id, workspace_id)

    def reconcile_quota(self, workspace_id: str) -> dict[str, int]:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            actual = conn.execute(
                "SELECT COALESCE(SUM(size_bytes), 0) AS total FROM objects WHERE workspace_id = ? AND is_deleted = 0 AND (expires_at IS NULL OR expires_at > ?)",
                (workspace_id, now),
            ).fetchone()["total"]
            prev = conn.execute("SELECT used_bytes FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()["used_bytes"]
            conn.execute(
                "UPDATE workspaces SET used_bytes = ?, updated_at = ? WHERE id = ?",
                (actual, now, workspace_id),
            )
        return {"previous_used_bytes": int(prev), "used_bytes": int(actual), "reconciled_used_bytes": int(actual)}
