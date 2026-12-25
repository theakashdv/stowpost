"""STOWPOST v2.0 (FOUNDRY) Storage Fabric, Lifecycle Policy, and Portability API routes."""

from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from pathlib import Path

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from core.lifecycle.policies import LifecyclePolicyService
from core.permissions.auth import Actor
from core.portability.exporter import PortabilityService
from core.storage.base import ObjectNotFoundError, ProviderUnavailableError
from core.storage.pools import PoolService
from server.api.deps import get_container, require_admin, require_scope
from server.api.state import AppContainer

router = APIRouter(prefix="/v1", tags=["v2-storage-fabric"])


def _pool_service(c: AppContainer) -> PoolService:
    svc = getattr(c, "pools", None)
    return svc if isinstance(svc, PoolService) else PoolService(c.db, c.providers, c.storage)


def _lifecycle_service(c: AppContainer) -> LifecyclePolicyService:
    svc = getattr(c, "lifecycle_policies", None)
    return svc if isinstance(svc, LifecyclePolicyService) else LifecyclePolicyService(c.db, c.providers)


def _portability_service(c: AppContainer) -> PortabilityService:
    svc = getattr(c, "portability", None)
    return svc if isinstance(svc, PortabilityService) else PortabilityService(c.config, c.db, c.providers)


class PoolCreateRequest(BaseModel):
    name: str
    purpose: str = "general"
    storage_class: str = "WARM"
    replication_count: int = Field(default=1, ge=1)
    min_free_bytes: int = Field(default=0, ge=0)
    max_object_bytes: int | None = None
    read_preference: str = "lowest_latency"
    write_preference: str = "highest_priority"
    retention_days: int | None = None


class PoolMemberAddRequest(BaseModel):
    provider_id: str
    priority: int = 100
    weight: int = 100
    storage_cost_per_gb: float = 0.0
    transfer_cost_per_gb: float = 0.0
    bandwidth_budget_mbps: int | None = None
    maintenance_mode: bool = False
    avg_latency_ms: float = 0.0


class DurabilityPolicyRequest(BaseModel):
    bucket_id: str
    profile: str = "SINGLE_COPY"
    min_replicas: int | None = None
    trash_retention_days: int = Field(default=30, ge=0)


class LifecycleRuleCreateRequest(BaseModel):
    bucket_id: str
    prefix: str = ""
    expire_days: int | None = None
    transition_class: str | None = None
    is_enabled: bool = True


class LifecycleExecuteRequest(BaseModel):
    confirm_destructive: bool = True


class PortabilityExportRequest(BaseModel):
    output_tar_path: str | None = None


class PortabilityImportRequest(BaseModel):
    archive_path: str
    target_workspace_id: str | None = None


# ── Storage Pools & Deterministic Placement ─────────────────────────────


@router.post("/pools")
async def create_pool(
    body: PoolCreateRequest,
    actor: Actor = Depends(require_scope("pools:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    pools = _pool_service(c)
    try:
        return pools.create_pool(
            actor.workspace_id,
            body.name,
            purpose=body.purpose,
            storage_class=body.storage_class,
            replication_count=body.replication_count,
            min_free_bytes=body.min_free_bytes,
            max_object_bytes=body.max_object_bytes,
            read_preference=body.read_preference,
            write_preference=body.write_preference,
            retention_days=body.retention_days,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        if "UNIQUE" in str(exc):
            raise HTTPException(status_code=409, detail="Storage pool name already exists")
        raise


@router.get("/pools")
async def list_pools(
    actor: Actor = Depends(require_scope("pools:read")),
    c: AppContainer = Depends(get_container),
):
    return _pool_service(c).list_pools(actor.workspace_id)


@router.get("/pools/{pool_id}/members")
async def list_pool_members(
    pool_id: str,
    actor: Actor = Depends(require_scope("pools:read")),
    c: AppContainer = Depends(get_container),
):
    pools = _pool_service(c)
    try:
        pool = pools.get_pool(actor.workspace_id, pool_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return pool.get("members", [])


@router.post("/pools/{pool_id}/members")
async def add_pool_member(
    pool_id: str,
    body: PoolMemberAddRequest,
    actor: Actor = Depends(require_scope("pools:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    pools = _pool_service(c)
    try:
        return pools.add_member(
            actor.workspace_id,
            pool_id,
            body.provider_id,
            priority=body.priority,
            weight=body.weight,
            storage_cost_per_gb=body.storage_cost_per_gb,
            transfer_cost_per_gb=body.transfer_cost_per_gb,
            bandwidth_budget_mbps=body.bandwidth_budget_mbps,
            maintenance_mode=body.maintenance_mode,
            avg_latency_ms=body.avg_latency_ms,
        )
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/pools/{pool_id}/upload")
async def upload_to_pool(
    pool_id: str,
    bucket_id: str = Form(...),
    object_key: str | None = Form(default=None),
    requires_public: bool = Form(default=False),
    requires_range: bool = Form(default=False),
    ttl_seconds: int | None = Form(default=None),
    file: UploadFile = File(...),
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    pools = _pool_service(c)
    key = object_key or file.filename or f"upload-{uuid.uuid4().hex[:8]}"
    try:
        record = await pools.upload_to_pool(
            workspace_id=actor.workspace_id,
            pool_id=pool_id,
            bucket_id=bucket_id,
            object_key=key,
            data=file.file,
            mime_type=file.content_type,
            requires_public=requires_public,
            requires_range=requires_range,
            ttl_seconds=ttl_seconds,
        )
        c.images.invalidate_object(str(record["id"]))
        return record
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get("/pools/{pool_id}/decisions")
async def list_pool_decisions(
    pool_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    actor: Actor = Depends(require_scope("pools:read")),
    c: AppContainer = Depends(get_container),
):
    pools = _pool_service(c)
    try:
        pools.get_pool(actor.workspace_id, pool_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return pools.list_decisions(actor.workspace_id, pool_id=pool_id, limit=limit)


# ── Durability Policies ─────────────────────────────────────────────────


@router.post("/durability")
async def upsert_durability_policy(
    body: DurabilityPolicyRequest,
    actor: Actor = Depends(require_scope("buckets:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    pools = _pool_service(c)
    try:
        return pools.upsert_durability_policy(
            actor.workspace_id,
            body.bucket_id,
            profile=body.profile,
            min_replicas=body.min_replicas,
            trash_retention_days=body.trash_retention_days,
        )
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/durability")
async def list_durability_policies(
    actor: Actor = Depends(require_scope("buckets:read")),
    c: AppContainer = Depends(get_container),
):
    return _pool_service(c).list_durability_policies(actor.workspace_id)


# ── Lifecycle Rules & Execution ─────────────────────────────────────────


@router.post("/lifecycle/rules")
async def create_lifecycle_rule(
    body: LifecycleRuleCreateRequest,
    actor: Actor = Depends(require_scope("buckets:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    policies = _lifecycle_service(c)
    try:
        return policies.create_rule(
            actor.workspace_id,
            body.bucket_id,
            prefix=body.prefix,
            expire_days=body.expire_days,
            transition_class=body.transition_class,
            is_enabled=body.is_enabled,
        )
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/lifecycle/dry-run")
async def dry_run_lifecycle_policies(
    actor: Actor = Depends(require_scope("buckets:read")),
    c: AppContainer = Depends(get_container),
):
    return _lifecycle_service(c).dry_run_policies(actor.workspace_id)


@router.post("/lifecycle/execute")
async def execute_lifecycle_policies(
    body: LifecycleExecuteRequest = Body(default_factory=LifecycleExecuteRequest),
    actor: Actor = Depends(require_scope("lifecycle:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    policies = _lifecycle_service(c)
    try:
        return await policies.execute_policies(
            actor.workspace_id,
            confirm_destructive=body.confirm_destructive,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── Workspace Portability ───────────────────────────────────────────────


@router.get("/portability/export")
async def download_portability_export(
    actor: Actor = Depends(require_scope("portability:read")),
    c: AppContainer = Depends(get_container),
):
    fd, tmp_name = tempfile.mkstemp(
        prefix=f"stowpost-export-{actor.workspace_id[:8]}-",
        suffix=".tar.gz",
    )
    os.close(fd)
    out_path = Path(tmp_name).resolve()
    portability = _portability_service(c)
    try:
        result = await asyncio.to_thread(portability.export_workspace, actor.workspace_id, out_path)
    except Exception:
        out_path.unlink(missing_ok=True)
        raise
    archive_path = Path(str(result["archive_path"]))
    return FileResponse(
        archive_path,
        media_type="application/gzip",
        filename=f"stowpost-export-{actor.workspace_id[:8]}.tar.gz",
        background=BackgroundTask(lambda p=archive_path: p.unlink(missing_ok=True)),
    )


@router.post("/portability/export")
async def export_workspace(
    body: PortabilityExportRequest = Body(default_factory=PortabilityExportRequest),
    actor: Actor = Depends(require_scope("portability:read")),
    c: AppContainer = Depends(get_container),
):
    ws_backups_dir = (c.config.backups_root / actor.workspace_id).resolve()
    if body.output_tar_path:
        out_path = Path(body.output_tar_path).resolve()
        if actor.role != "admin" and ws_backups_dir not in out_path.parents:
            raise HTTPException(
                status_code=403,
                detail="Only administrators may export outside workspace backup directory",
            )
    else:
        ws_backups_dir.mkdir(parents=True, exist_ok=True)
        out_path = (
            ws_backups_dir / f"stowpost-export-{actor.workspace_id[:8]}-{uuid.uuid4().hex[:8]}.tar.gz"
        ).resolve()

    if out_path.exists():
        raise HTTPException(status_code=409, detail="Target export archive already exists")

    portability = _portability_service(c)
    try:
        return await asyncio.to_thread(portability.export_workspace, actor.workspace_id, out_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/portability/import")
async def import_workspace(
    body: PortabilityImportRequest,
    actor: Actor = Depends(require_admin),
    c: AppContainer = Depends(get_container),
):
    if not actor.has_scope("portability:write"):
        raise HTTPException(status_code=403, detail="Missing required scope: portability:write")
    target_ws = body.target_workspace_id or actor.workspace_id
    portability = _portability_service(c)
    try:
        return await asyncio.to_thread(portability.import_workspace, target_ws, Path(body.archive_path))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
