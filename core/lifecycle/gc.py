"""Temporary object expiration enforcement, trash purge, and asynchronous garbage collection."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from core.config import StowpostConfig
from core.metadata.db import Database, utcnow_iso
from core.storage.base import ObjectNotFoundError
from providers.factory import ProviderRegistry

logger = logging.getLogger("stowpost.lifecycle.gc")


class LifecycleGarbageCollector:
    """Cleans expired temporary objects, stale multipart uploads, and orphaned cache artifacts."""

    def __init__(self, config: StowpostConfig, db: Database, providers: ProviderRegistry) -> None:
        self.config = config
        self.db = db
        self.providers = providers

    async def collect_expired(self) -> dict[str, int]:
        now = utcnow_iso()
        expired_objects = 0
        cleaned_uploads = 0
        failed_cleanups = 0
        reclaimed_bytes = 0

        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT o.id, o.workspace_id, o.size_bytes, o.is_deleted
                FROM objects o
                WHERE o.expires_at IS NOT NULL AND o.expires_at <= ? AND o.availability_state != 'expired'
                """,
                (now,),
            ).fetchall()

        for row in rows:
            with self.db.read() as conn:
                locs = conn.execute(
                    "SELECT id, provider_id, physical_key FROM object_locations WHERE object_id = ? AND status = 'active'",
                    (row["id"],),
                ).fetchall()
            all_deleted = True
            for loc in locs:
                try:
                    provider = self.providers.get_provider(loc["provider_id"], row["workspace_id"])
                    await provider.delete_object(loc["physical_key"])
                except ObjectNotFoundError:
                    pass
                except Exception as exc:
                    all_deleted = False
                    failed_cleanups += 1
                    logger.warning("GC failed to delete physical key %s: %s", loc["physical_key"], exc)

            with self.db.transaction() as conn:
                if all_deleted:
                    conn.execute(
                        "UPDATE objects SET is_deleted = 1, availability_state = 'expired', updated_at = ? WHERE id = ?",
                        (now, row["id"]),
                    )
                    conn.execute(
                        "UPDATE object_locations SET status = 'deleted' WHERE object_id = ?",
                        (row["id"],),
                    )
                    conn.execute(
                        "UPDATE temporary_objects SET expired_locked = 1, cleaned_at = ? WHERE object_id = ?",
                        (now, row["id"]),
                    )
                    conn.execute("DELETE FROM objects_fts WHERE object_id = ?", (row["id"],))
                    if not row["is_deleted"]:
                        conn.execute(
                            "UPDATE workspaces SET used_bytes = MAX(0, used_bytes - ?), updated_at = ? WHERE id = ?",
                            (row["size_bytes"], now, row["workspace_id"]),
                        )
                        reclaimed_bytes += int(row["size_bytes"])
                    expired_objects += 1
                else:
                    # Immediately revoke access while keeping physical cleanup retryable
                    conn.execute(
                        "UPDATE temporary_objects SET expired_locked = 1 WHERE object_id = ?",
                        (row["id"],),
                    )

        with self.db.read() as conn:
            stale_uploads = conn.execute(
                "SELECT id, workspace_id, provider_id, object_key, provider_upload_id FROM multipart_uploads WHERE status = 'initiated' AND expires_at <= ?",
                (now,),
            ).fetchall()
        for up in stale_uploads:
            aborted = True
            try:
                provider = self.providers.get_provider(up["provider_id"], up["workspace_id"])
                if up["provider_upload_id"]:
                    await provider.abort_multipart_upload(up["object_key"], up["provider_upload_id"])
            except Exception as exc:
                aborted = False
                failed_cleanups += 1
                logger.warning("GC failed to abort expired multipart upload %s: %s", up["id"], exc)
            if aborted:
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE multipart_uploads SET status = 'expired', updated_at = ? WHERE id = ?",
                        (now, up["id"]),
                    )
                cleaned_uploads += 1

        with self.db.read() as conn:
            stale_tus = conn.execute(
                "SELECT id, staging_path FROM tus_uploads WHERE status IN ('created', 'uploading') AND expires_at <= ?",
                (now,),
            ).fetchall()
        for tus_row in stale_tus:
            Path(str(tus_row["staging_path"])).unlink(missing_ok=True)
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE tus_uploads SET status = 'expired', reserved_bytes = 0, updated_at = ? WHERE id = ? AND status IN ('created', 'uploading')",
                    (now, tus_row["id"]),
                )
            cleaned_uploads += 1

        return {
            "expired_objects": expired_objects,
            "cleaned_uploads": cleaned_uploads,
            "failed_cleanups": failed_cleanups,
            "reclaimed_bytes": reclaimed_bytes,
        }

    def cleanup_startup_temps(self) -> int:
        removed = 0
        if self.config.temp_root.is_dir():
            for p in self.config.temp_root.iterdir():
                if p.name.startswith(".tmp-"):
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink(missing_ok=True)
                    removed += 1
        return removed
