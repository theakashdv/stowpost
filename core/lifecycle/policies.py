"""Declarative lifecycle policy rules, dry-run preview, expiration, and trash purge."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from core.metadata.db import Database, utcnow_iso
from core.storage.base import ObjectNotFoundError, StorageClass
from providers.factory import ProviderRegistry

logger = logging.getLogger("stowpost.lifecycle.policies")
DEFAULT_TRASH_RETENTION_DAYS = 30


def _cutoff_iso(days: int, now_dt: datetime) -> str:
    return (now_dt - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class LifecyclePolicyService:
    """Manages bucket lifecycle rules, safe dry-run previews, expiration, and trash purge."""

    def __init__(self, db: Database, providers: ProviderRegistry) -> None:
        self.db = db
        self.providers = providers

    def create_rule(
        self,
        workspace_id: str,
        bucket_id: str,
        *,
        prefix: str = "",
        expire_days: int | None = None,
        transition_class: str | None = None,
        is_enabled: bool = True,
    ) -> dict[str, object]:
        if expire_days is None and transition_class is None:
            raise ValueError("Lifecycle rule must specify expire_days or transition_class")
        if expire_days is not None and expire_days < 0:
            raise ValueError("expire_days cannot be negative")
        if transition_class is not None:
            StorageClass(transition_class)

        clean_prefix = prefix.strip().lstrip("/")
        rule_id = str(uuid.uuid4())
        now = utcnow_iso()

        with self.db.transaction() as conn:
            bucket = conn.execute(
                "SELECT id FROM buckets WHERE id = ? AND workspace_id = ?",
                (bucket_id, workspace_id),
            ).fetchone()
            if not bucket:
                raise ObjectNotFoundError("Bucket not found in workspace")

            conn.execute(
                """
                INSERT INTO lifecycle_rules
                (id, bucket_id, prefix, expire_days, transition_class, is_enabled, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (rule_id, bucket_id, clean_prefix, expire_days, transition_class, int(is_enabled), now),
            )

        return {
            "id": rule_id,
            "workspace_id": workspace_id,
            "bucket_id": bucket_id,
            "prefix": clean_prefix,
            "expire_days": expire_days,
            "transition_class": transition_class,
            "is_enabled": bool(is_enabled),
            "created_at": now,
        }

    def list_rules(self, workspace_id: str, bucket_id: str | None = None) -> list[dict[str, object]]:
        with self.db.read() as conn:
            if bucket_id:
                rows = conn.execute(
                    """
                    SELECT r.*, b.workspace_id, b.name AS bucket_name
                    FROM lifecycle_rules r
                    JOIN buckets b ON b.id = r.bucket_id
                    WHERE b.workspace_id = ? AND r.bucket_id = ?
                    ORDER BY r.created_at DESC
                    """,
                    (workspace_id, bucket_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT r.*, b.workspace_id, b.name AS bucket_name
                    FROM lifecycle_rules r
                    JOIN buckets b ON b.id = r.bucket_id
                    WHERE b.workspace_id = ?
                    ORDER BY r.created_at DESC
                    """,
                    (workspace_id,),
                ).fetchall()
        return [{**dict(r), "is_enabled": bool(r["is_enabled"])} for r in rows]

    def _plan_actions(self, workspace_id: str) -> dict[str, object]:
        now_dt = datetime.now(timezone.utc)
        planned: dict[str, dict[str, object]] = {}

        with self.db.read() as conn:
            durability_rows = conn.execute(
                "SELECT bucket_id, trash_retention_days FROM durability_policies WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchall()
            retention_by_bucket = {r["bucket_id"]: int(r["trash_retention_days"]) for r in durability_rows}

            # 1. Soft-deleted objects past trash_retention_days -> permanent trash purge
            trashed = conn.execute(
                """
                SELECT o.id, o.bucket_id, o.project_id, o.object_key, o.size_bytes, o.deleted_at,
                       b.name AS bucket_name, p.name AS project_name
                FROM objects o
                JOIN buckets b ON b.id = o.bucket_id
                JOIN projects p ON p.id = o.project_id
                WHERE o.workspace_id = ? AND o.is_deleted = 1 AND o.availability_state = 'deleted'
                      AND o.deleted_at IS NOT NULL
                """,
                (workspace_id,),
            ).fetchall()

            for obj in trashed:
                retention_days = retention_by_bucket.get(obj["bucket_id"], DEFAULT_TRASH_RETENTION_DAYS)
                cutoff = _cutoff_iso(retention_days, now_dt)
                if obj["deleted_at"] <= cutoff:
                    planned[obj["id"]] = {
                        "object_id": obj["id"],
                        "object_key": obj["object_key"],
                        "bucket_id": obj["bucket_id"],
                        "bucket_name": obj["bucket_name"],
                        "project_id": obj["project_id"],
                        "project_name": obj["project_name"],
                        "size_bytes": int(obj["size_bytes"]),
                        "action": "trash_purge",
                        "target_class": None,
                        "rule_id": None,
                        "reason": f"Soft-deleted at {obj['deleted_at']} exceeds trash_retention_days={retention_days}",
                    }

            # 2. Active objects matching enabled lifecycle rules
            rules = conn.execute(
                """
                SELECT r.*, b.name AS bucket_name, b.project_id, p.name AS project_name
                FROM lifecycle_rules r
                JOIN buckets b ON b.id = r.bucket_id
                JOIN projects p ON p.id = b.project_id
                WHERE b.workspace_id = ? AND r.is_enabled = 1
                ORDER BY r.created_at ASC
                """,
                (workspace_id,),
            ).fetchall()

            if rules:
                bucket_ids = sorted({r["bucket_id"] for r in rules})
                placeholders = ",".join("?" for _ in bucket_ids)
                active_objs = conn.execute(
                    f"""
                    SELECT id, bucket_id, project_id, object_key, size_bytes, storage_class, created_at
                    FROM objects
                    WHERE workspace_id = ? AND is_deleted = 0 AND bucket_id IN ({placeholders})
                    """,
                    [workspace_id, *bucket_ids],
                ).fetchall()

                objs_by_bucket: dict[str, list] = {}
                for obj in active_objs:
                    objs_by_bucket.setdefault(obj["bucket_id"], []).append(obj)

                for rule in rules:
                    prefix = rule["prefix"] or ""
                    for obj in objs_by_bucket.get(rule["bucket_id"], []):
                        if prefix and not obj["object_key"].startswith(prefix):
                            continue
                        oid = obj["id"]
                        existing_plan = planned.get(oid)

                        if rule["expire_days"] is not None:
                            cutoff = _cutoff_iso(int(rule["expire_days"]), now_dt)
                            if obj["created_at"] <= cutoff:
                                planned[oid] = {
                                    "object_id": oid,
                                    "object_key": obj["object_key"],
                                    "bucket_id": rule["bucket_id"],
                                    "bucket_name": rule["bucket_name"],
                                    "project_id": rule["project_id"],
                                    "project_name": rule["project_name"],
                                    "size_bytes": int(obj["size_bytes"]),
                                    "action": "expire",
                                    "target_class": None,
                                    "rule_id": rule["id"],
                                    "reason": f"Matched lifecycle rule {rule['id']} expire_days={rule['expire_days']}",
                                }
                                continue

                        if (
                            rule["transition_class"] is not None
                            and obj["storage_class"] != rule["transition_class"]
                            and (existing_plan is None or existing_plan["action"] not in ("expire", "trash_purge"))
                        ):
                            planned[oid] = {
                                "object_id": oid,
                                "object_key": obj["object_key"],
                                "bucket_id": rule["bucket_id"],
                                "bucket_name": rule["bucket_name"],
                                "project_id": rule["project_id"],
                                "project_name": rule["project_name"],
                                "size_bytes": int(obj["size_bytes"]),
                                "action": "transition",
                                "target_class": rule["transition_class"],
                                "rule_id": rule["id"],
                                "reason": f"Transition storage class {obj['storage_class']} -> {rule['transition_class']}",
                            }

        items = list(planned.values())
        reclaimed = sum(int(i["size_bytes"]) for i in items if i["action"] in ("expire", "trash_purge"))
        affected_projects = sorted({str(i["project_id"]) for i in items})
        has_destructive = any(i["action"] in ("expire", "trash_purge") for i in items)

        return {
            "affected_object_count": len(items),
            "estimated_reclaimed_bytes": reclaimed,
            "affected_projects": affected_projects,
            "rollback_available": not has_destructive,
            "items": items,
        }

    def dry_run_policies(self, workspace_id: str) -> dict[str, object]:
        return self._plan_actions(workspace_id)

    async def _release_object_blobs(self, workspace_id: str, object_id: str) -> tuple[bool, int, set[str]]:
        """Decrement content_blobs ref_count and delete unreferenced physical blobs for an object."""
        with self.db.read() as conn:
            locs = conn.execute(
                """
                SELECT id, provider_id, physical_key
                FROM object_locations
                WHERE object_id = ? AND status = 'active'
                """,
                (object_id,),
            ).fetchall()

        all_ok = True
        failed_cleanups = 0
        failed_location_ids: set[str] = set()
        delete_targets: list[tuple[str, str, str | None]] = []

        with self.db.transaction() as conn:
            for loc in locs:
                blob = conn.execute(
                    """
                    SELECT id, ref_count FROM content_blobs
                    WHERE workspace_id = ? AND provider_id = ? AND physical_key = ?
                    """,
                    (workspace_id, loc["provider_id"], loc["physical_key"]),
                ).fetchone()
                if blob:
                    if int(blob["ref_count"]) > 1:
                        conn.execute(
                            "UPDATE content_blobs SET ref_count = ref_count - 1 WHERE id = ?",
                            (blob["id"],),
                        )
                    else:
                        conn.execute("DELETE FROM content_blobs WHERE id = ?", (blob["id"],))
                        delete_targets.append((loc["provider_id"], loc["physical_key"], loc["id"]))
                else:
                    delete_targets.append((loc["provider_id"], loc["physical_key"], loc["id"]))

        for provider_id, physical_key, loc_id in delete_targets:
            try:
                provider = self.providers.get_provider(provider_id, workspace_id)
                await provider.delete_object(physical_key)
            except ObjectNotFoundError:
                pass
            except Exception as exc:
                all_ok = False
                failed_cleanups += 1
                if loc_id:
                    failed_location_ids.add(str(loc_id))
                logger.warning("Lifecycle cleanup failed for %s on provider %s: %s", physical_key, provider_id, exc)

        return all_ok, failed_cleanups, failed_location_ids

    async def execute_policies(self, workspace_id: str, confirm_destructive: bool = True) -> dict[str, object]:
        plan = self._plan_actions(workspace_id)
        items: list[dict[str, object]] = list(plan["items"])  # type: ignore[arg-type]
        has_destructive = any(item["action"] in ("expire", "trash_purge") for item in items)

        if has_destructive and not confirm_destructive:
            raise ValueError("Destructive lifecycle actions (expire/trash_purge) require confirm_destructive=True")

        now = utcnow_iso()
        expired_count = 0
        purged_count = 0
        transitioned_count = 0
        reclaimed_bytes = 0
        failed_cleanups = 0

        for item in items:
            oid = str(item["object_id"])
            action = str(item["action"])

            if action == "transition":
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE objects SET storage_class = ?, updated_at = ? WHERE id = ? AND workspace_id = ? AND is_deleted = 0",
                        (item["target_class"], now, oid, workspace_id),
                    )
                transitioned_count += 1
                continue

            all_ok, loc_failures, failed_loc_ids = await self._release_object_blobs(workspace_id, oid)
            failed_cleanups += loc_failures

            with self.db.transaction() as conn:
                if action == "expire":
                    conn.execute(
                        "UPDATE objects SET is_deleted = 1, availability_state = 'expired', updated_at = ? WHERE id = ? AND workspace_id = ?",
                        (now, oid, workspace_id),
                    )
                    if not failed_loc_ids:
                        conn.execute(
                            "UPDATE object_locations SET status = 'deleted' WHERE object_id = ?",
                            (oid,),
                        )
                    else:
                        placeholders = ",".join("?" for _ in failed_loc_ids)
                        conn.execute(
                            f"UPDATE object_locations SET status = 'delete_failed' WHERE object_id = ? AND id IN ({placeholders})",
                            (oid, *sorted(failed_loc_ids)),
                        )
                        conn.execute(
                            f"UPDATE object_locations SET status = 'deleted' WHERE object_id = ? AND id NOT IN ({placeholders})",
                            (oid, *sorted(failed_loc_ids)),
                        )
                    conn.execute("DELETE FROM objects_fts WHERE object_id = ?", (oid,))
                    conn.execute(
                        "UPDATE workspaces SET used_bytes = MAX(0, used_bytes - ?), updated_at = ? WHERE id = ?",
                        (int(item["size_bytes"]), now, workspace_id),
                    )
                    expired_count += 1
                    reclaimed_bytes += int(item["size_bytes"])
                elif action == "trash_purge":
                    if all_ok:
                        conn.execute("DELETE FROM objects_fts WHERE object_id = ?", (oid,))
                        conn.execute("DELETE FROM objects WHERE id = ? AND workspace_id = ?", (oid, workspace_id))
                        purged_count += 1
                        reclaimed_bytes += int(item["size_bytes"])

        # Sweep any orphaned zero-ref content_blobs in workspace
        with self.db.read() as conn:
            orphans = conn.execute(
                "SELECT id, provider_id, physical_key FROM content_blobs WHERE workspace_id = ? AND ref_count <= 0",
                (workspace_id,),
            ).fetchall()
        for orphan in orphans:
            try:
                provider = self.providers.get_provider(orphan["provider_id"], workspace_id)
                await provider.delete_object(orphan["physical_key"])
            except ObjectNotFoundError:
                pass
            except Exception as exc:
                failed_cleanups += 1
                logger.warning("Orphan blob cleanup failed for %s: %s", orphan["physical_key"], exc)
                continue
            with self.db.transaction() as conn:
                conn.execute("DELETE FROM content_blobs WHERE id = ?", (orphan["id"],))

        return {
            "workspace_id": workspace_id,
            "executed_count": expired_count + purged_count + transitioned_count,
            "expired_count": expired_count,
            "purged_count": purged_count,
            "transitioned_count": transitioned_count,
            "reclaimed_bytes": reclaimed_bytes,
            "failed_cleanups": failed_cleanups,
            "items": items,
        }
