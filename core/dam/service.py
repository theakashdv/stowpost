"""Digital Asset Management (DAM) service: collections, tags, saved searches, duplicates, and batch actions."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import tempfile
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from core.config import StowpostConfig
from core.metadata.db import Database, utcnow_iso
from core.permissions.auth import sha256_hex
from core.search.service import SearchService
from core.storage.base import ObjectNotFoundError
from core.storage.service import StorageService

logger = logging.getLogger("stowpost.dam")

_MAX_BATCH_ITEMS = 200
_MAX_EXPORT_ZIP_BYTES = 100 * 1024 * 1024


def _normalize_tag(tag: str) -> str:
    cleaned = tag.strip().lower()
    if not cleaned or len(cleaned) > 64:
        raise ValueError("Tag must be between 1 and 64 characters")
    if any(ord(ch) < 32 for ch in cleaned):
        raise ValueError("Tag contains invalid control characters")
    return cleaned


def _safe_zip_member(object_key: str, used_names: set[str]) -> str:
    parts = [p for p in object_key.replace("\\", "/").split("/") if p and p not in (".", "..")]
    candidate = "/".join(parts) if parts else "file"
    if candidate not in used_names:
        used_names.add(candidate)
        return candidate
    pure = PurePosixPath(candidate)
    stem = pure.stem
    suffix = pure.suffix
    parent = str(pure.parent)
    idx = 1
    while True:
        alt_name = f"{stem}_{idx}{suffix}"
        alt = f"{parent}/{alt_name}" if parent != "." else alt_name
        if alt not in used_names:
            used_names.add(alt)
            return alt
        idx += 1


class DamService:
    """Manages collections, object tags, saved searches, duplicate detection, and batch operations."""

    def __init__(
        self,
        db: Database,
        storage: StorageService | None = None,
        config: StowpostConfig | None = None,
    ) -> None:
        self.db = db
        self.storage = storage
        self.config = config
        self._search = SearchService(db)

    def _assert_active_object(self, conn, workspace_id: str, object_id: str, now: str) -> dict[str, Any]:
        row = conn.execute(
            """
            SELECT * FROM objects
            WHERE id = ? AND workspace_id = ? AND is_deleted = 0
              AND (expires_at IS NULL OR expires_at > ?)
            """,
            (object_id, workspace_id, now),
        ).fetchone()
        if not row:
            raise ObjectNotFoundError(f"Object not found: {object_id}")
        return dict(row)

    # ── Collections ──────────────────────────────────────────────────────

    def create_collection(
        self,
        workspace_id: str,
        name: str,
        *,
        description: str = "",
        color_label: str = "cobalt",
        is_smart: bool = False,
        smart_query: str | None = None,
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 120:
            raise ValueError("Collection name must be between 1 and 120 characters")
        clean_query = smart_query.strip() if smart_query is not None else None
        if is_smart:
            if not clean_query:
                raise ValueError("Smart collections require a non-empty smart_query")
            # Validate operator syntax at creation time
            self._search.search(workspace_id, clean_query, limit=1)

        cid = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM collections WHERE workspace_id = ? AND name = ?",
                (workspace_id, clean_name),
            ).fetchone()
            if existing:
                raise ValueError(f"Collection '{clean_name}' already exists in workspace")
            conn.execute(
                """
                INSERT INTO collections
                (id, workspace_id, name, description, color_label, is_smart, smart_query,
                 share_token_hash, share_expires_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                """,
                (
                    cid,
                    workspace_id,
                    clean_name,
                    description.strip(),
                    color_label.strip() or "cobalt",
                    int(is_smart),
                    clean_query,
                    now,
                    now,
                ),
            )
        return {
            "id": cid,
            "workspace_id": workspace_id,
            "name": clean_name,
            "description": description.strip(),
            "color_label": color_label.strip() or "cobalt",
            "is_smart": bool(is_smart),
            "smart_query": clean_query,
            "is_shared": False,
            "share_expires_at": None,
            "item_count": 0,
            "created_at": now,
            "updated_at": now,
        }

    def list_collections(self, workspace_id: str) -> list[dict[str, Any]]:
        now = utcnow_iso()
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT c.*, COUNT(o.id) AS item_count
                FROM collections c
                LEFT JOIN collection_items ci ON ci.collection_id = c.id
                LEFT JOIN objects o ON o.id = ci.object_id
                    AND o.workspace_id = c.workspace_id
                    AND o.is_deleted = 0
                    AND (o.expires_at IS NULL OR o.expires_at > ?)
                WHERE c.workspace_id = ?
                GROUP BY c.id
                ORDER BY c.created_at DESC
                """,
                (now, workspace_id),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            token_hash = item.pop("share_token_hash", None)
            item["is_smart"] = bool(item["is_smart"])
            item["is_shared"] = bool(
                token_hash and (item["share_expires_at"] is None or item["share_expires_at"] > now)
            )
            out.append(item)
        return out

    def get_collection(self, workspace_id: str, collection_id: str) -> dict[str, Any]:
        now = utcnow_iso()
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM collections WHERE id = ? AND workspace_id = ?",
                (collection_id, workspace_id),
            ).fetchone()
            if not row:
                raise LookupError("Collection not found")
            item_rows = conn.execute(
                """
                SELECT o.id, o.bucket_id, o.object_key, o.mime_type, o.size_bytes,
                       o.sha256, o.etag, o.storage_class, o.created_at, o.updated_at,
                       ci.added_at
                FROM collection_items ci
                JOIN objects o ON o.id = ci.object_id
                WHERE ci.collection_id = ? AND o.workspace_id = ? AND o.is_deleted = 0
                  AND (o.expires_at IS NULL OR o.expires_at > ?)
                ORDER BY ci.added_at DESC
                """,
                (collection_id, workspace_id, now),
            ).fetchall()

        data = dict(row)
        token_hash = data.pop("share_token_hash", None)
        data["is_smart"] = bool(data["is_smart"])
        data["is_shared"] = bool(
            token_hash and (data["share_expires_at"] is None or data["share_expires_at"] > now)
        )
        if data["is_smart"] and data.get("smart_query"):
            smart_res = self._search.search(workspace_id, str(data["smart_query"]), limit=100)
            data["items"] = smart_res["items"]
        else:
            data["items"] = [dict(r) for r in item_rows]
        data["item_count"] = len(data["items"])
        return data

    def add_item(self, workspace_id: str, collection_id: str, object_id: str) -> dict[str, Any]:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            col = conn.execute(
                "SELECT id, is_smart FROM collections WHERE id = ? AND workspace_id = ?",
                (collection_id, workspace_id),
            ).fetchone()
            if not col:
                raise LookupError("Collection not found")
            if col["is_smart"]:
                raise ValueError("Cannot manually add items to a smart collection")
            self._assert_active_object(conn, workspace_id, object_id, now)
            conn.execute(
                "INSERT OR IGNORE INTO collection_items (collection_id, object_id, added_at) VALUES (?, ?, ?)",
                (collection_id, object_id, now),
            )
            conn.execute(
                "UPDATE collections SET updated_at = ? WHERE id = ? AND workspace_id = ?",
                (now, collection_id, workspace_id),
            )
        return {"collection_id": collection_id, "object_id": object_id, "added_at": now}

    def remove_item(self, workspace_id: str, collection_id: str, object_id: str) -> dict[str, Any]:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            col = conn.execute(
                "SELECT id FROM collections WHERE id = ? AND workspace_id = ?",
                (collection_id, workspace_id),
            ).fetchone()
            if not col:
                raise LookupError("Collection not found")
            cur = conn.execute(
                "DELETE FROM collection_items WHERE collection_id = ? AND object_id = ?",
                (collection_id, object_id),
            )
            conn.execute(
                "UPDATE collections SET updated_at = ? WHERE id = ? AND workspace_id = ?",
                (now, collection_id, workspace_id),
            )
        return {"collection_id": collection_id, "object_id": object_id, "removed": cur.rowcount > 0}

    def share_collection(
        self,
        workspace_id: str,
        collection_id: str,
        *,
        expires_in_seconds: int | None = 86400,
    ) -> dict[str, Any]:
        if expires_in_seconds is not None and expires_in_seconds <= 0:
            raise ValueError("expires_in_seconds must be positive")
        raw_token = secrets.token_urlsafe(24)
        token_hash = sha256_hex(raw_token)
        now = utcnow_iso()
        expires_at = (
            (datetime.now(timezone.utc) + timedelta(seconds=expires_in_seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            if expires_in_seconds is not None
            else None
        )
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE collections
                SET share_token_hash = ?, share_expires_at = ?, updated_at = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (token_hash, expires_at, now, collection_id, workspace_id),
            )
            if cur.rowcount == 0:
                raise LookupError("Collection not found")
        return {
            "collection_id": collection_id,
            "token": raw_token,
            "share_expires_at": expires_at,
            "url": f"/v1/collections/shared/{raw_token}",
        }

    def resolve_shared_collection(self, share_token: str) -> dict[str, Any]:
        token_hash = sha256_hex(share_token)
        now = utcnow_iso()
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT id, workspace_id, share_expires_at FROM collections WHERE share_token_hash = ?",
                (token_hash,),
            ).fetchone()
        if not row:
            raise LookupError("Shared collection not found")
        if row["share_expires_at"] and row["share_expires_at"] <= now:
            raise PermissionError("Collection share link has expired")
        col = self.get_collection(row["workspace_id"], row["id"])
        col.pop("workspace_id", None)
        if isinstance(col.get("items"), list):
            for entry in col["items"]:
                if isinstance(entry, dict):
                    entry.pop("workspace_id", None)
                    entry.pop("project_id", None)
        return col

    # ── Object Tags ──────────────────────────────────────────────────────

    def add_tag(
        self,
        workspace_id: str,
        object_id: str,
        tag: str,
        *,
        color: str = "slate",
    ) -> dict[str, Any]:
        clean_tag = _normalize_tag(tag)
        clean_color = color.strip().lower() or "slate"
        now = utcnow_iso()
        with self.db.transaction() as conn:
            self._assert_active_object(conn, workspace_id, object_id, now)
            conn.execute(
                """
                INSERT OR REPLACE INTO object_tags (workspace_id, object_id, tag, color, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (workspace_id, object_id, clean_tag, clean_color, now),
            )
        return {
            "workspace_id": workspace_id,
            "object_id": object_id,
            "tag": clean_tag,
            "color": clean_color,
            "created_at": now,
        }

    def remove_tag(self, workspace_id: str, object_id: str, tag: str) -> dict[str, Any]:
        clean_tag = _normalize_tag(tag)
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM object_tags WHERE workspace_id = ? AND object_id = ? AND tag = ?",
                (workspace_id, object_id, clean_tag),
            )
        return {"object_id": object_id, "tag": clean_tag, "removed": cur.rowcount > 0}

    def list_tags(self, workspace_id: str, object_id: str | None = None) -> list[dict[str, Any]]:
        now = utcnow_iso()
        with self.db.read() as conn:
            if object_id:
                self._assert_active_object(conn, workspace_id, object_id, now)
                rows = conn.execute(
                    """
                    SELECT object_id, tag, color, created_at
                    FROM object_tags
                    WHERE workspace_id = ? AND object_id = ?
                    ORDER BY tag ASC
                    """,
                    (workspace_id, object_id),
                ).fetchall()
                return [dict(r) for r in rows]

            rows = conn.execute(
                """
                SELECT ot.tag, MAX(ot.color) AS color, COUNT(o.id) AS object_count
                FROM object_tags ot
                JOIN objects o ON o.id = ot.object_id AND o.workspace_id = ot.workspace_id
                WHERE ot.workspace_id = ? AND o.is_deleted = 0
                  AND (o.expires_at IS NULL OR o.expires_at > ?)
                GROUP BY ot.tag
                ORDER BY object_count DESC, ot.tag ASC
                """,
                (workspace_id, now),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── Saved Searches ───────────────────────────────────────────────────

    def create_saved_search(self, workspace_id: str, name: str, query: str) -> dict[str, Any]:
        clean_name = name.strip()
        clean_query = query.strip()
        if not clean_name or len(clean_name) > 120:
            raise ValueError("Saved search name must be between 1 and 120 characters")
        if not clean_query:
            raise ValueError("Saved search query cannot be empty")
        # Validate query operators before saving
        self._search.search(workspace_id, clean_query, limit=1)

        sid = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO saved_searches (id, workspace_id, name, query, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (sid, workspace_id, clean_name, clean_query, now),
            )
        return {
            "id": sid,
            "workspace_id": workspace_id,
            "name": clean_name,
            "query": clean_query,
            "created_at": now,
        }

    def list_saved_searches(self, workspace_id: str) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM saved_searches WHERE workspace_id = ? ORDER BY created_at DESC",
                (workspace_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_saved_search(self, workspace_id: str, search_id: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM saved_searches WHERE id = ? AND workspace_id = ?",
                (search_id, workspace_id),
            )
            if cur.rowcount == 0:
                raise LookupError("Saved search not found")
        return {"id": search_id, "deleted": True}

    # ── Duplicate Detection ──────────────────────────────────────────────

    def find_duplicates(self, workspace_id: str, *, limit: int = 100) -> dict[str, Any]:
        bounded_limit = max(1, min(int(limit), 200))
        now = utcnow_iso()
        with self.db.read() as conn:
            dup_hashes = conn.execute(
                """
                SELECT sha256, COUNT(*) AS cnt, MAX(size_bytes) AS size_bytes
                FROM objects
                WHERE workspace_id = ? AND is_deleted = 0
                  AND (expires_at IS NULL OR expires_at > ?)
                  AND sha256 != ''
                GROUP BY sha256
                HAVING COUNT(*) > 1
                ORDER BY (COUNT(*) - 1) * MAX(size_bytes) DESC
                LIMIT ?
                """,
                (workspace_id, now, bounded_limit),
            ).fetchall()

            groups: list[dict[str, Any]] = []
            reclaimable_bytes = 0
            for drow in dup_hashes:
                sha = drow["sha256"]
                obj_rows = conn.execute(
                    """
                    SELECT id, bucket_id, object_key, mime_type, size_bytes, created_at, updated_at
                    FROM objects
                    WHERE workspace_id = ? AND sha256 = ? AND is_deleted = 0
                      AND (expires_at IS NULL OR expires_at > ?)
                    ORDER BY created_at ASC
                    """,
                    (workspace_id, sha, now),
                ).fetchall()
                objs = [dict(o) for o in obj_rows]
                if len(objs) > 1:
                    unit_size = int(objs[0]["size_bytes"])
                    wasted = unit_size * (len(objs) - 1)
                    reclaimable_bytes += wasted
                    groups.append(
                        {
                            "sha256": sha,
                            "count": len(objs),
                            "size_bytes": unit_size,
                            "reclaimable_bytes": wasted,
                            "objects": objs,
                        }
                    )

        return {
            "workspace_id": workspace_id,
            "total_groups": len(groups),
            "reclaimable_bytes": reclaimable_bytes,
            "groups": groups,
        }

    # ── Batch Actions ────────────────────────────────────────────────────

    async def batch_action(
        self,
        workspace_id: str,
        action: str,
        object_ids: list[str],
        *,
        target_bucket_id: str | None = None,
        tag: str | None = None,
        color: str = "slate",
    ) -> dict[str, Any]:
        clean_action = action.strip().lower()
        if clean_action not in ("move", "tag", "delete", "export_zip"):
            raise ValueError(f"Unsupported batch action: {action!r}")

        deduped_ids = list(dict.fromkeys(oid.strip() for oid in object_ids if oid and oid.strip()))
        if not deduped_ids:
            raise ValueError("object_ids cannot be empty")
        if len(deduped_ids) > _MAX_BATCH_ITEMS:
            raise ValueError(f"Batch action supports at most {_MAX_BATCH_ITEMS} objects per request")

        if clean_action == "tag":
            if not tag:
                raise ValueError("tag is required for batch 'tag' action")
            succeeded: list[str] = []
            failed: list[dict[str, str]] = []
            for oid in deduped_ids:
                try:
                    self.add_tag(workspace_id, oid, tag, color=color)
                    succeeded.append(oid)
                except Exception as exc:
                    failed.append({"object_id": oid, "error": str(exc)})
            return {"action": "tag", "tag": _normalize_tag(tag), "succeeded": succeeded, "failed": failed}

        if clean_action == "delete":
            succeeded = []
            failed = []
            for oid in deduped_ids:
                try:
                    if self.storage is not None:
                        self.storage.soft_delete_object(workspace_id, oid)
                    else:
                        self._soft_delete_direct(workspace_id, oid)
                    succeeded.append(oid)
                except Exception as exc:
                    failed.append({"object_id": oid, "error": str(exc)})
            return {"action": "delete", "succeeded": succeeded, "failed": failed}

        if clean_action == "move":
            if self.storage is None:
                raise RuntimeError("StorageService is required for batch move")
            if not target_bucket_id:
                raise ValueError("target_bucket_id is required for batch 'move' action")
            with self.db.read() as conn:
                bucket = conn.execute(
                    "SELECT id FROM buckets WHERE id = ? AND workspace_id = ?",
                    (target_bucket_id, workspace_id),
                ).fetchone()
                if not bucket:
                    raise LookupError("Target bucket not found in workspace")

            moved: list[dict[str, str]] = []
            failed = []
            for oid in deduped_ids:
                try:
                    rec, stream = await self.storage.open_object_stream(oid, workspace_id)
                    if rec["bucket_id"] == target_bucket_id:
                        moved.append({"source_id": oid, "target_id": oid})
                        continue
                    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stage:
                        async for chunk in stream:
                            stage.write(chunk)
                        stage.seek(0)
                        new_rec = await self.storage.put_object(
                            workspace_id=workspace_id,
                            bucket_id=target_bucket_id,
                            object_key=str(rec["object_key"]),
                            data=stage,
                            mime_type=str(rec["mime_type"]),
                            metadata=rec.get("metadata") if isinstance(rec.get("metadata"), dict) else None,
                        )
                    self.storage.soft_delete_object(workspace_id, oid)
                    moved.append({"source_id": oid, "target_id": str(new_rec["id"])})
                except Exception as exc:
                    failed.append({"object_id": oid, "error": str(exc)})
            return {
                "action": "move",
                "target_bucket_id": target_bucket_id,
                "succeeded": moved,
                "failed": failed,
            }

        # export_zip (streamed to temp file without buffering entire archive in memory)
        if self.storage is None:
            raise RuntimeError("StorageService is required for batch export_zip")
        fd, tmp_zip_name = tempfile.mkstemp(prefix="stowpost-batch-", suffix=".zip")
        os.close(fd)
        tmp_zip_path = Path(tmp_zip_name)
        used_names: set[str] = set()
        exported_ids: list[str] = []
        failed = []
        total_raw_bytes = 0

        try:
            with zipfile.ZipFile(tmp_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for oid in deduped_ids:
                    try:
                        rec, stream = await self.storage.open_object_stream(oid, workspace_id)
                        obj_size = int(rec["size_bytes"])
                        if total_raw_bytes + obj_size > _MAX_EXPORT_ZIP_BYTES:
                            raise ValueError("Export archive exceeds maximum allowed size")
                        member_name = _safe_zip_member(str(rec["object_key"]), used_names)
                        with zf.open(member_name, "w") as member_fh:
                            written_for_obj = 0
                            async for chunk in stream:
                                written_for_obj += len(chunk)
                                if total_raw_bytes + written_for_obj > _MAX_EXPORT_ZIP_BYTES:
                                    raise ValueError("Export archive exceeds maximum allowed size")
                                await asyncio.to_thread(member_fh.write, chunk)
                        total_raw_bytes += written_for_obj
                        exported_ids.append(oid)
                    except Exception as exc:
                        logger.warning("Batch export skipped object %s: %s", oid, exc)
                        failed.append({"object_id": oid, "error": "Object unavailable for export"})

            if not exported_ids:
                raise ObjectNotFoundError("No valid objects could be exported")

            zip_size = tmp_zip_path.stat().st_size
            return {
                "action": "export_zip",
                "file_count": len(exported_ids),
                "total_bytes": total_raw_bytes,
                "zip_size_bytes": zip_size,
                "succeeded": exported_ids,
                "failed": failed,
                "zip_path": str(tmp_zip_path),
            }
        except Exception:
            tmp_zip_path.unlink(missing_ok=True)
            raise

    def _soft_delete_direct(self, workspace_id: str, object_id: str) -> None:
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
