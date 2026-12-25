"""Unified storage pools, deterministic placement engine, synchronous replication, and durability policies."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import BinaryIO

from core.metadata.db import Database, utcnow_iso
from core.storage.base import (
    ObjectNotFoundError,
    ProviderUnavailableError,
    StorageClass,
)
from core.storage.service import StorageService
from providers.factory import ProviderRegistry

logger = logging.getLogger("stowpost.pools")

VALID_READ_PREFERENCES = ("lowest_latency", "highest_priority", "lowest_cost", "weighted")
VALID_WRITE_PREFERENCES = ("highest_priority", "lowest_cost", "lowest_latency", "weighted", "balanced")
DURABILITY_PROFILE_REPLICAS: dict[str, int] = {
    "SINGLE_COPY": 1,
    "MIRRORED": 2,
    "DISTRIBUTED": 3,
    "ARCHIVAL": 2,
    "CUSTOM": 1,
}


def _local_free_bytes(config_json: str) -> int | None:
    try:
        cfg = json.loads(config_json or "{}")
    except json.JSONDecodeError as exc:
        logger.warning("Malformed provider config JSON in _local_free_bytes: %s", exc)
        return None
    root_dir = cfg.get("root_dir")
    if not root_dir:
        return None
    path = Path(str(root_dir))
    probe = path if path.exists() else path.parent
    while probe and not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if not probe.exists():
        return None
    return int(shutil.disk_usage(probe).free)


class PlacementEngine:
    """Deterministic, explainable provider selection engine (rule/score-based, never LLM-driven)."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def select_provider(
        self,
        workspace_id: str,
        pool_id: str,
        size_bytes: int = 0,
        requires_public: bool = False,
        requires_range: bool = False,
        *,
        object_id: str | None = None,
        exclude_provider_ids: set[str] | None = None,
        record_decision: bool = True,
    ) -> dict[str, object]:
        if size_bytes < 0:
            raise ValueError("size_bytes cannot be negative")
        excluded = exclude_provider_ids or set()

        with self.db.read() as conn:
            pool = conn.execute(
                "SELECT * FROM storage_pools WHERE id = ? AND workspace_id = ?",
                (pool_id, workspace_id),
            ).fetchone()
            if not pool:
                raise ObjectNotFoundError(f"Storage pool {pool_id} not found in workspace")

            if pool["max_object_bytes"] is not None and size_bytes > int(pool["max_object_bytes"]):
                raise ValueError(
                    f"Object size ({size_bytes} bytes) exceeds pool '{pool['name']}' max_object_bytes ({pool['max_object_bytes']})"
                )

            members = conn.execute(
                """
                SELECT m.*, p.name AS provider_name, p.kind AS provider_kind, p.config_json,
                       p.capabilities_json, p.is_enabled, p.health_status
                FROM storage_pool_members m
                JOIN storage_providers p ON p.id = m.provider_id
                WHERE m.pool_id = ? AND p.workspace_id = ?
                ORDER BY m.priority DESC, m.weight DESC, m.provider_id ASC
                """,
                (pool_id, workspace_id),
            ).fetchall()

        if not members:
            raise ProviderUnavailableError(f"Storage pool '{pool['name']}' has no configured provider members")

        eligible: list[dict[str, object]] = []
        rejected: list[dict[str, str]] = []
        min_free = int(pool["min_free_bytes"] or 0)

        for row in members:
            pid = row["provider_id"]
            pname = row["provider_name"]
            if pid in excluded:
                rejected.append({"provider_id": pid, "provider_name": pname, "reason": "already_selected_for_replica"})
                continue
            if not row["is_enabled"]:
                rejected.append({"provider_id": pid, "provider_name": pname, "reason": "provider_disabled"})
                continue
            if row["maintenance_mode"]:
                rejected.append({"provider_id": pid, "provider_name": pname, "reason": "maintenance_mode"})
                continue
            if row["health_status"] == "unavailable":
                rejected.append({"provider_id": pid, "provider_name": pname, "reason": "health_unavailable"})
                continue

            caps = json.loads(row["capabilities_json"] or "{}")
            if requires_public and not caps.get("supports_public_serving", False):
                rejected.append({"provider_id": pid, "provider_name": pname, "reason": "missing_public_serving"})
                continue
            if requires_range and not caps.get("supports_range_read", False):
                rejected.append({"provider_id": pid, "provider_name": pname, "reason": "missing_range_read"})
                continue
            prov_max = caps.get("max_object_bytes")
            if prov_max is not None and size_bytes > int(prov_max):
                rejected.append({"provider_id": pid, "provider_name": pname, "reason": "exceeds_provider_max_object_bytes"})
                continue

            if row["provider_kind"] == "local" and (min_free > 0 or size_bytes > 0):
                free_bytes = _local_free_bytes(row["config_json"])
                if free_bytes is not None and (free_bytes - size_bytes) < min_free:
                    rejected.append({"provider_id": pid, "provider_name": pname, "reason": "insufficient_free_space"})
                    continue

            eligible.append(dict(row))

        if not eligible:
            rej_summary = "; ".join(f"{r['provider_name']}:{r['reason']}" for r in rejected)
            raise ProviderUnavailableError(
                f"No eligible storage provider in pool '{pool['name']}' (rejected: {rej_summary})"
            )

        pref = pool["write_preference"] or "highest_priority"

        def _rank_key(cand: dict[str, object]) -> tuple:
            prio = int(cand["priority"])
            weight = int(cand["weight"])
            storage_cost = float(cand["storage_cost_per_gb"])
            transfer_cost = float(cand["transfer_cost_per_gb"])
            total_cost = storage_cost + transfer_cost
            latency = float(cand["avg_latency_ms"])
            pid = str(cand["provider_id"])

            if pref == "lowest_cost":
                score = round(1000.0 - total_cost * 100.0 + prio * 0.1 - latency * 0.01, 4)
                cand["_score"] = score
                return (total_cost, -prio, -weight, latency, pid)
            if pref == "lowest_latency":
                score = round(1000.0 - latency + prio * 0.1 - total_cost * 0.5, 4)
                cand["_score"] = score
                return (latency, -prio, -weight, total_cost, pid)
            if pref in ("weighted", "balanced"):
                score = round(prio * 10.0 + weight - total_cost * 5.0 - latency * 0.1, 4)
                cand["_score"] = score
                return (-score, -prio, -weight, pid)
            # Default: highest_priority
            score = round(prio * 100.0 + weight - total_cost - latency * 0.01, 4)
            cand["_score"] = score
            return (-prio, -weight, total_cost, latency, pid)

        chosen = min(eligible, key=_rank_key)
        score_payload = {
            "preference": pref,
            "score": chosen["_score"],
            "priority": int(chosen["priority"]),
            "weight": int(chosen["weight"]),
            "storage_cost_per_gb": float(chosen["storage_cost_per_gb"]),
            "transfer_cost_per_gb": float(chosen["transfer_cost_per_gb"]),
            "avg_latency_ms": float(chosen["avg_latency_ms"]),
            "size_bytes": size_bytes,
            "requires_public": requires_public,
            "requires_range": requires_range,
            "eligible_count": len(eligible),
            "rejected": rejected,
        }

        rej_reasons = ", ".join(sorted({r["reason"] for r in rejected}))
        rej_clause = f"; {len(rejected)} candidate(s) excluded ({rej_reasons})" if rejected else ""
        reason = (
            f"Selected provider '{chosen['provider_name']}' (kind={chosen['provider_kind']}, "
            f"priority={chosen['priority']}, weight={chosen['weight']}, "
            f"storage_cost=${float(chosen['storage_cost_per_gb']):.4f}/GB, "
            f"latency={float(chosen['avg_latency_ms']):.1f}ms) for pool '{pool['name']}' "
            f"using '{pref}' (size_bytes={size_bytes}, requires_public={requires_public}, "
            f"requires_range={requires_range}; {len(eligible)} eligible{rej_clause})"
        )

        now = utcnow_iso()
        decision_id = str(uuid.uuid4())
        if record_decision:
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO placement_decisions
                    (id, workspace_id, object_id, pool_id, chosen_provider_id, reason, score_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        decision_id,
                        workspace_id,
                        object_id,
                        pool_id,
                        chosen["provider_id"],
                        reason,
                        json.dumps(score_payload),
                        now,
                    ),
                )

        return {
            "decision_id": decision_id if record_decision else None,
            "workspace_id": workspace_id,
            "pool_id": pool_id,
            "object_id": object_id,
            "provider_id": chosen["provider_id"],
            "chosen_provider_id": chosen["provider_id"],
            "provider_name": chosen["provider_name"],
            "provider_kind": chosen["provider_kind"],
            "reason": reason,
            "score": score_payload,
            "created_at": now,
        }


class PoolService:
    """Manages storage pools, pool memberships, replicated uploads, placement logs, and durability policies."""

    def __init__(
        self,
        db: Database,
        providers: ProviderRegistry,
        storage: StorageService | None = None,
    ) -> None:
        self.db = db
        self.providers = providers
        self.storage = storage
        self.placement = PlacementEngine(db)

    def create_pool(
        self,
        workspace_id: str,
        name: str,
        *,
        purpose: str = "general",
        storage_class: str = StorageClass.WARM.value,
        replication_count: int = 1,
        min_free_bytes: int = 0,
        max_object_bytes: int | None = None,
        read_preference: str = "lowest_latency",
        write_preference: str = "highest_priority",
        retention_days: int | None = None,
    ) -> dict[str, object]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Pool name cannot be empty")
        StorageClass(storage_class)
        if replication_count < 1:
            raise ValueError("replication_count must be at least 1")
        if min_free_bytes < 0:
            raise ValueError("min_free_bytes cannot be negative")
        if max_object_bytes is not None and max_object_bytes < 1:
            raise ValueError("max_object_bytes must be positive")
        if retention_days is not None and retention_days < 1:
            raise ValueError("retention_days must be positive")
        if read_preference not in VALID_READ_PREFERENCES:
            raise ValueError(f"Unsupported read_preference: {read_preference}")
        if write_preference not in VALID_WRITE_PREFERENCES:
            raise ValueError(f"Unsupported write_preference: {write_preference}")

        pool_id = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO storage_pools
                (id, workspace_id, name, purpose, storage_class, replication_count, min_free_bytes,
                 max_object_bytes, read_preference, write_preference, retention_days, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pool_id,
                    workspace_id,
                    clean_name,
                    purpose.strip() or "general",
                    storage_class,
                    replication_count,
                    min_free_bytes,
                    max_object_bytes,
                    read_preference,
                    write_preference,
                    retention_days,
                    now,
                    now,
                ),
            )
        return self.get_pool(workspace_id, pool_id)

    def get_pool(self, workspace_id: str, pool_id: str) -> dict[str, object]:
        with self.db.read() as conn:
            pool = conn.execute(
                "SELECT * FROM storage_pools WHERE id = ? AND workspace_id = ?",
                (pool_id, workspace_id),
            ).fetchone()
            if not pool:
                raise ObjectNotFoundError(f"Storage pool {pool_id} not found")
            members = conn.execute(
                """
                SELECT m.*, p.name AS provider_name, p.kind AS provider_kind,
                       p.is_enabled, p.health_status
                FROM storage_pool_members m
                JOIN storage_providers p ON p.id = m.provider_id
                WHERE m.pool_id = ?
                ORDER BY m.priority DESC, m.weight DESC, m.provider_id ASC
                """,
                (pool_id,),
            ).fetchall()
        out = dict(pool)
        out["members"] = [
            {
                **dict(m),
                "maintenance_mode": bool(m["maintenance_mode"]),
                "is_enabled": bool(m["is_enabled"]),
            }
            for m in members
        ]
        return out

    def list_pools(self, workspace_id: str) -> list[dict[str, object]]:
        with self.db.read() as conn:
            pools = conn.execute(
                "SELECT id FROM storage_pools WHERE workspace_id = ? ORDER BY created_at DESC",
                (workspace_id,),
            ).fetchall()
        return [self.get_pool(workspace_id, row["id"]) for row in pools]

    def add_member(
        self,
        workspace_id: str,
        pool_id: str,
        provider_id: str,
        *,
        priority: int = 100,
        weight: int = 100,
        storage_cost_per_gb: float = 0.0,
        transfer_cost_per_gb: float = 0.0,
        bandwidth_budget_mbps: int | None = None,
        maintenance_mode: bool = False,
        avg_latency_ms: float = 0.0,
    ) -> dict[str, object]:
        if weight < 0:
            raise ValueError("weight cannot be negative")
        if storage_cost_per_gb < 0 or transfer_cost_per_gb < 0:
            raise ValueError("costs cannot be negative")
        if bandwidth_budget_mbps is not None and bandwidth_budget_mbps < 1:
            raise ValueError("bandwidth_budget_mbps must be positive")
        if avg_latency_ms < 0:
            raise ValueError("avg_latency_ms cannot be negative")

        with self.db.transaction() as conn:
            pool = conn.execute(
                "SELECT id FROM storage_pools WHERE id = ? AND workspace_id = ?",
                (pool_id, workspace_id),
            ).fetchone()
            if not pool:
                raise ObjectNotFoundError(f"Storage pool {pool_id} not found")
            prov = conn.execute(
                "SELECT id, name, kind FROM storage_providers WHERE id = ? AND workspace_id = ?",
                (provider_id, workspace_id),
            ).fetchone()
            if not prov:
                raise ObjectNotFoundError(f"Storage provider {provider_id} not found in workspace")

            conn.execute(
                """
                INSERT INTO storage_pool_members
                (pool_id, provider_id, priority, weight, storage_cost_per_gb, transfer_cost_per_gb,
                 bandwidth_budget_mbps, maintenance_mode, avg_latency_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(pool_id, provider_id) DO UPDATE SET
                    priority = excluded.priority,
                    weight = excluded.weight,
                    storage_cost_per_gb = excluded.storage_cost_per_gb,
                    transfer_cost_per_gb = excluded.transfer_cost_per_gb,
                    bandwidth_budget_mbps = excluded.bandwidth_budget_mbps,
                    maintenance_mode = excluded.maintenance_mode,
                    avg_latency_ms = excluded.avg_latency_ms
                """,
                (
                    pool_id,
                    provider_id,
                    priority,
                    weight,
                    float(storage_cost_per_gb),
                    float(transfer_cost_per_gb),
                    bandwidth_budget_mbps,
                    int(maintenance_mode),
                    float(avg_latency_ms),
                ),
            )
            conn.execute(
                "UPDATE storage_pools SET updated_at = ? WHERE id = ?",
                (utcnow_iso(), pool_id),
            )

        return {
            "pool_id": pool_id,
            "provider_id": provider_id,
            "provider_name": prov["name"],
            "provider_kind": prov["kind"],
            "priority": priority,
            "weight": weight,
            "storage_cost_per_gb": float(storage_cost_per_gb),
            "transfer_cost_per_gb": float(transfer_cost_per_gb),
            "bandwidth_budget_mbps": bandwidth_budget_mbps,
            "maintenance_mode": bool(maintenance_mode),
            "avg_latency_ms": float(avg_latency_ms),
        }

    def list_decisions(
        self, workspace_id: str, pool_id: str | None = None, limit: int = 100
    ) -> list[dict[str, object]]:
        with self.db.read() as conn:
            if pool_id:
                rows = conn.execute(
                    """
                    SELECT d.*, p.name AS chosen_provider_name
                    FROM placement_decisions d
                    LEFT JOIN storage_providers p ON p.id = d.chosen_provider_id
                    WHERE d.workspace_id = ? AND d.pool_id = ?
                    ORDER BY d.created_at DESC
                    LIMIT ?
                    """,
                    (workspace_id, pool_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT d.*, p.name AS chosen_provider_name
                    FROM placement_decisions d
                    LEFT JOIN storage_providers p ON p.id = d.chosen_provider_id
                    WHERE d.workspace_id = ?
                    ORDER BY d.created_at DESC
                    LIMIT ?
                    """,
                    (workspace_id, limit),
                ).fetchall()
        results: list[dict[str, object]] = []
        for r in rows:
            item = dict(r)
            item["score"] = json.loads(item.pop("score_json") or "{}")
            results.append(item)
        return results

    def _record_decision(self, decision: dict[str, object], object_id: str) -> str:
        decision_id = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO placement_decisions
                (id, workspace_id, object_id, pool_id, chosen_provider_id, reason, score_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision_id,
                    decision["workspace_id"],
                    object_id,
                    decision["pool_id"],
                    decision["chosen_provider_id"],
                    decision["reason"],
                    json.dumps(decision["score"]),
                    now,
                ),
            )
        return decision_id

    async def upload_to_pool(
        self,
        *,
        workspace_id: str,
        pool_id: str,
        bucket_id: str,
        object_key: str,
        data: BinaryIO | bytes,
        mime_type: str | None = None,
        requires_public: bool = False,
        requires_range: bool = False,
        ttl_seconds: int | None = None,
        metadata: dict[str, object] | None = None,
        deduplicate: bool = True,
    ) -> dict[str, object]:
        if self.storage is None:
            raise RuntimeError("PoolService requires StorageService for upload_to_pool")

        pool = self.get_pool(workspace_id, pool_id)
        with self.db.read() as conn:
            bucket = conn.execute(
                "SELECT id FROM buckets WHERE id = ? AND workspace_id = ?",
                (bucket_id, workspace_id),
            ).fetchone()
            if not bucket:
                raise ObjectNotFoundError("Bucket not found")
            policy = conn.execute(
                "SELECT min_replicas FROM durability_policies WHERE bucket_id = ? AND workspace_id = ?",
                (bucket_id, workspace_id),
            ).fetchone()

        target_copies = max(1, int(pool["replication_count"]))
        if policy is not None:
            target_copies = max(target_copies, int(policy["min_replicas"]))

        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stage:
            if isinstance(data, (bytes, bytearray)):
                stage.write(data)
                size_bytes = len(data)
            else:
                def _copy_to_stage() -> int:
                    total = 0
                    while True:
                        chunk = data.read(65536)
                        if not chunk:
                            break
                        stage.write(chunk)
                        total += len(chunk)
                    return total

                size_bytes = await asyncio.to_thread(_copy_to_stage)

            if size_bytes > self.storage.config.max_upload_bytes:
                raise ValueError(
                    f"Object exceeds maximum configured upload limit ({self.storage.config.max_upload_bytes} bytes)"
                )

            selected: list[dict[str, object]] = []
            excluded: set[str] = set()
            for _ in range(target_copies):
                decision = self.placement.select_provider(
                    workspace_id,
                    pool_id,
                    size_bytes=size_bytes,
                    requires_public=requires_public,
                    requires_range=requires_range,
                    exclude_provider_ids=excluded,
                    record_decision=False,
                )
                selected.append(decision)
                excluded.add(str(decision["chosen_provider_id"]))

            primary_decision = selected[0]
            stage.seek(0)
            record = await self.storage.put_object(
                workspace_id=workspace_id,
                bucket_id=bucket_id,
                object_key=object_key,
                data=stage,
                mime_type=mime_type,
                storage_class=str(pool["storage_class"]),
                provider_id=str(primary_decision["chosen_provider_id"]),
                ttl_seconds=ttl_seconds,
                metadata=metadata,
                deduplicate=deduplicate,
            )

            object_id = str(record["id"])
            version_id = str(record["current_version_id"])
            primary_decision_id = self._record_decision(primary_decision, object_id)
            recorded_decisions = [{**primary_decision, "decision_id": primary_decision_id, "role": "primary"}]

            committed_replicas: list[tuple[str, str]] = []
            try:
                for idx, rep_decision in enumerate(selected[1:], start=1):
                    rep_provider_id = str(rep_decision["chosen_provider_id"])
                    rep_provider = self.providers.get_provider(rep_provider_id, workspace_id)
                    rep_key = f"{bucket_id[:8]}/{object_id[:12]}/{version_id[:8]}.rep-{idx}.blob"
                    stage.seek(0)
                    rep_meta = await rep_provider.put_object(rep_key, stage)
                    now = utcnow_iso()
                    final_rep_key = rep_key
                    cleanup_dup = False

                    try:
                        with self.db.transaction() as conn:
                            if deduplicate and rep_meta.sha256 and rep_meta.size_bytes > 0:
                                blob = conn.execute(
                                    "SELECT id, physical_key FROM content_blobs WHERE workspace_id = ? AND provider_id = ? AND sha256 = ?",
                                    (workspace_id, rep_provider_id, rep_meta.sha256),
                                ).fetchone()
                                if blob:
                                    final_rep_key = blob["physical_key"]
                                    conn.execute(
                                        "UPDATE content_blobs SET ref_count = ref_count + 1 WHERE id = ?",
                                        (blob["id"],),
                                    )
                                    cleanup_dup = True
                                else:
                                    conn.execute(
                                        """
                                        INSERT INTO content_blobs
                                        (id, workspace_id, provider_id, sha256, physical_key, size_bytes, ref_count, created_at)
                                        VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                                        """,
                                        (
                                            str(uuid.uuid4()),
                                            workspace_id,
                                            rep_provider_id,
                                            rep_meta.sha256,
                                            rep_key,
                                            rep_meta.size_bytes,
                                            now,
                                        ),
                                    )

                            conn.execute(
                                """
                                INSERT INTO object_locations
                                (id, object_id, version_id, provider_id, physical_key, replica_role, status, size_bytes, sha256, verified_at, created_at)
                                VALUES (?, ?, ?, ?, ?, 'replica', 'active', ?, ?, ?, ?)
                                """,
                                (
                                    str(uuid.uuid4()),
                                    object_id,
                                    version_id,
                                    rep_provider_id,
                                    final_rep_key,
                                    rep_meta.size_bytes,
                                    rep_meta.sha256 or str(record["sha256"]),
                                    now,
                                    now,
                                ),
                            )
                    except Exception:
                        await rep_provider.delete_object(rep_key)
                        raise

                    if cleanup_dup and final_rep_key != rep_key:
                        await rep_provider.delete_object(rep_key)
                    else:
                        committed_replicas.append((rep_provider_id, final_rep_key))

                    rep_decision_id = self._record_decision(rep_decision, object_id)
                    recorded_decisions.append({**rep_decision, "decision_id": rep_decision_id, "role": "replica"})
            except Exception:
                # Compensate: mark primary degraded or clean soft-deleted primary so under-replicated upload never masquerades as healthy
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE objects SET availability_state = 'degraded', updated_at = ? WHERE id = ? AND workspace_id = ?",
                        (utcnow_iso(), object_id, workspace_id),
                    )
                for comp_pid, comp_key in committed_replicas:
                    try:
                        await self.providers.get_provider(comp_pid, workspace_id).delete_object(comp_key)
                    except Exception as comp_exc:
                        logger.warning("Compensation cleanup failed for %s: %s", comp_key, comp_exc)
                raise

        final_record = self.storage.get_object_record(object_id, workspace_id)
        final_record["pool_id"] = pool_id
        final_record["placement_decisions"] = recorded_decisions
        return final_record

    # ── Durability Policies CRUD ─────────────────────────────────────────

    def upsert_durability_policy(
        self,
        workspace_id: str,
        bucket_id: str,
        *,
        profile: str = "SINGLE_COPY",
        min_replicas: int | None = None,
        trash_retention_days: int = 30,
    ) -> dict[str, object]:
        clean_profile = profile.strip().upper()
        if clean_profile not in DURABILITY_PROFILE_REPLICAS:
            raise ValueError(f"Unsupported durability profile: {profile}")
        effective_replicas = min_replicas if min_replicas is not None else DURABILITY_PROFILE_REPLICAS[clean_profile]
        if effective_replicas < 1:
            raise ValueError("min_replicas must be at least 1")
        if trash_retention_days < 0:
            raise ValueError("trash_retention_days cannot be negative")

        now = utcnow_iso()
        policy_id = str(uuid.uuid4())
        with self.db.transaction() as conn:
            bucket = conn.execute(
                "SELECT id FROM buckets WHERE id = ? AND workspace_id = ?",
                (bucket_id, workspace_id),
            ).fetchone()
            if not bucket:
                raise ObjectNotFoundError("Bucket not found in workspace")

            conn.execute(
                """
                INSERT INTO durability_policies
                (id, workspace_id, bucket_id, profile, min_replicas, trash_retention_days, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(bucket_id) DO UPDATE SET
                    profile = excluded.profile,
                    min_replicas = excluded.min_replicas,
                    trash_retention_days = excluded.trash_retention_days
                """,
                (policy_id, workspace_id, bucket_id, clean_profile, effective_replicas, trash_retention_days, now),
            )
            row = conn.execute(
                "SELECT * FROM durability_policies WHERE bucket_id = ? AND workspace_id = ?",
                (bucket_id, workspace_id),
            ).fetchone()
        return dict(row)

    def get_durability_policy(self, workspace_id: str, bucket_id: str) -> dict[str, object] | None:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM durability_policies WHERE bucket_id = ? AND workspace_id = ?",
                (bucket_id, workspace_id),
            ).fetchone()
        return dict(row) if row else None

    def list_durability_policies(self, workspace_id: str) -> list[dict[str, object]]:
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT dp.*, b.name AS bucket_name
                FROM durability_policies dp
                JOIN buckets b ON b.id = dp.bucket_id
                WHERE dp.workspace_id = ?
                ORDER BY dp.created_at DESC
                """,
                (workspace_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_durability_policy(self, workspace_id: str, bucket_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM durability_policies WHERE bucket_id = ? AND workspace_id = ?",
                (bucket_id, workspace_id),
            )
            return cur.rowcount > 0
