"""STOWPOST V5 Virtual Console backend routes: SSE events, telemetry, terminal, explorer ops, editor & preferences."""

from __future__ import annotations

import asyncio
import ctypes
import io
import json
import os
import platform
import shlex
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from core.deployments.sites import DeploymentError
from core.metadata.db import utcnow_iso
from core.permissions.auth import Actor, sha256_hex
from core.search.service import SearchService
from core.storage.base import (
    ObjectNotFoundError,
    ProviderUnavailableError,
    VersionConflictError,
)
from core.storage.service import normalize_object_key
from core.transfers.tus import TusError
from server.api.deps import get_container, require_actor, require_scope, require_writer
from server.api.state import ACTIVE_TRANSFERS, CACHE_HITS, CACHE_MISSES, HTTP_REQUESTS, AppContainer

router = APIRouter(prefix="/v1", tags=["v5-console"])

_MAX_EDITOR_READ_BYTES = 2 * 1024 * 1024
_FORBIDDEN_PREF_KEYS = ("token", "password", "secret", "api_key", "private_key", "session")


# ── OS Telemetry Helpers (Honest Unavailability) ─────────────────────────


def _read_os_memory() -> dict[str, int | None]:
    total_bytes: int | None = None
    available_bytes: int | None = None
    process_rss_bytes: int | None = None

    if os.name == "nt":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_uint32),
                    ("dwMemoryLoad", ctypes.c_uint32),
                    ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
                total_bytes = int(stat.ullTotalPhys)
                available_bytes = int(stat.ullAvailPhys)

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_uint32),
                    ("PageFaultCount", ctypes.c_uint32),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            h_proc = ctypes.windll.kernel32.GetCurrentProcess()  # type: ignore[attr-defined]
            if ctypes.windll.psapi.GetProcessMemoryInfo(h_proc, ctypes.byref(pmc), pmc.cb):  # type: ignore[attr-defined]
                process_rss_bytes = int(pmc.WorkingSetSize)
        except Exception:
            pass
    else:
        try:
            meminfo: dict[str, int] = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    if ":" in line:
                        k, val = line.split(":", 1)
                        num = val.strip().split(" ")[0]
                        if num.isdigit():
                            meminfo[k.strip()] = int(num) * 1024
            total_bytes = meminfo.get("MemTotal")
            available_bytes = meminfo.get("MemAvailable")
        except Exception:
            pass
        try:
            import resource

            usage = resource.getrusage(resource.RUSAGE_SELF)
            process_rss_bytes = int(usage.ru_maxrss) * (1 if platform.system() == "Darwin" else 1024)
        except Exception:
            pass

    return {
        "total_bytes": total_bytes,
        "available_bytes": available_bytes,
        "used_bytes": (total_bytes - available_bytes) if (total_bytes is not None and available_bytes is not None) else None,
        "process_rss_bytes": process_rss_bytes,
    }


def _read_cpu_info() -> dict[str, object]:
    load_1m: float | None = None
    if hasattr(os, "getloadavg"):
        try:
            load_1m = round(float(os.getloadavg()[0]), 3)
        except OSError:
            load_1m = None
    pt = os.times()
    return {
        "cpu_count": os.cpu_count(),
        "load_avg_1m": load_1m,
        "process_user_sec": round(float(pt.user), 3),
        "process_system_sec": round(float(pt.system), 3),
    }


def _counter_total(counter) -> float:
    total = 0.0
    for metric in counter.collect():
        for sample in metric.samples:
            if sample.name.endswith("_total"):
                total += float(sample.value)
    return total


def _strip_sensitive_prefs(value: object) -> object:
    if isinstance(value, dict):
        cleaned: dict[str, object] = {}
        for k, v in value.items():
            kl = str(k).lower()
            if any(bad in kl for bad in _FORBIDDEN_PREF_KEYS):
                continue
            cleaned[str(k)] = _strip_sensitive_prefs(v)
        return cleaned
    if isinstance(value, list):
        return [_strip_sensitive_prefs(item) for item in value[:200]]
    return value


# ── Request Models ───────────────────────────────────────────────────────


class ObjectRenameRequest(BaseModel):
    new_key: str


class ObjectTextUpdateRequest(BaseModel):
    content: str
    expected_version_id: str | None = None
    mime_type: str | None = None


class SiteFilesDeployRequest(BaseModel):
    files: dict[str, str] = Field(min_length=1, max_length=2000)


class WorkspaceCreateRequest(BaseModel):
    name: str
    quota_bytes: int | None = None


class WorkspaceSwitchRequest(BaseModel):
    workspace_id: str


class TerminalExecuteRequest(BaseModel):
    command: str


class ConsolePreferencesRequest(BaseModel):
    mode: str = "workspace"
    theme: str = "light"
    density: str = "compact"
    state: dict[str, Any] = Field(default_factory=dict)


# ── Real-Time SSE Event Subscription (/v1/events) ────────────────────────


@router.get("/events/history")
async def get_event_history(
    since_id: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    items = c.events.history(actor.workspace_id, since_id=since_id, limit=limit)
    return {"items": items, "latest_id": items[-1]["id"] if items else since_id}


@router.get("/events/stream")
async def stream_workspace_events(
    request: Request,
    last_event_id: int = Query(default=0, ge=0),
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    hdr_last = request.headers.get("last-event-id")
    effective_last = int(hdr_last) if (hdr_last and hdr_last.isdigit()) else last_event_id

    async def _gen():
        init_payload = json.dumps({"workspace_id": actor.workspace_id, "connected_at": utcnow_iso()})
        yield f"event: connected\ndata: {init_payload}\n\n"
        async for evt in c.events.subscribe(actor.workspace_id, last_event_id=effective_last):
            if await request.is_disconnected():
                break
            if evt is None:
                yield ": keepalive\n\n"
            else:
                yield f"id: {evt.id}\nevent: {evt.event_type}\ndata: {json.dumps(evt.to_dict())}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ── System Telemetry & Worker Controls ───────────────────────────────────


@router.get("/system/metrics")
async def system_metrics(
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    disk_data = shutil.disk_usage(c.config.storage_root)
    hits = _counter_total(CACHE_HITS)
    misses = _counter_total(CACHE_MISSES)
    reqs = _counter_total(HTTP_REQUESTS)
    cache_total = hits + misses
    hit_ratio = round(hits / cache_total, 4) if cache_total > 0 else None

    with c.db.read() as conn:
        class_rows = conn.execute(
            """
            SELECT storage_class, COUNT(*) AS obj_count, COALESCE(SUM(size_bytes), 0) AS total_bytes
            FROM objects WHERE workspace_id = ? AND is_deleted = 0
            GROUP BY storage_class
            """,
            (actor.workspace_id,),
        ).fetchall()
        job_counts = conn.execute(
            """
            SELECT status, COUNT(*) AS cnt
            FROM processing_jobs WHERE workspace_id = ?
            GROUP BY status
            """,
            (actor.workspace_id,),
        ).fetchall()
        active_tus = conn.execute(
            "SELECT COUNT(*) AS cnt FROM tus_uploads WHERE workspace_id = ? AND status IN ('created', 'uploading', 'finalizing')",
            (actor.workspace_id,),
        ).fetchone()["cnt"]
        prov_rows = conn.execute(
            "SELECT health_status, COUNT(*) AS cnt FROM storage_providers WHERE workspace_id = ? GROUP BY health_status",
            (actor.workspace_id,),
        ).fetchall()

    return {
        "timestamp": utcnow_iso(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu": _read_cpu_info(),
        "memory": _read_os_memory(),
        "local_disk": {
            "path": str(c.config.storage_root),
            "total_bytes": int(disk_data.total),
            "used_bytes": int(disk_data.used),
            "free_bytes": int(disk_data.free),
        },
        "application": {
            "http_requests_total": int(reqs),
            "active_transfers": int(ACTIVE_TRANSFERS._value.get()),  # type: ignore[attr-defined]
            "media_cache_hits": int(hits),
            "media_cache_misses": int(misses),
            "cache_hit_ratio": hit_ratio,
            "active_tus_uploads": int(active_tus),
            "jobs_by_status": {str(r["status"]): int(r["cnt"]) for r in job_counts},
            "providers_by_health": {str(r["health_status"]): int(r["cnt"]) for r in prov_rows},
            "storage_by_class": [dict(r) for r in class_rows],
        },
    }


@router.get("/tus")
async def list_tus_uploads(
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    owner = actor.user_id or f"workspace-key:{actor.workspace_id}"
    with c.db.read() as conn:
        rows = conn.execute(
            """
            SELECT id, bucket_id, object_key, mime_type, storage_class,
                   upload_length, upload_offset, status, finalized_object_id,
                   expires_at, created_at, updated_at
            FROM tus_uploads
            WHERE workspace_id = ? AND user_id = ?
            ORDER BY updated_at DESC LIMIT 100
            """,
            (actor.workspace_id, owner),
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/jobs/{job_id}/cancel")
async def cancel_processing_job(
    job_id: str,
    actor: Actor = Depends(require_writer),
    c: AppContainer = Depends(get_container),
):
    try:
        res = c.worker.cancel_job(actor.workspace_id, job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    c.events.publish(actor.workspace_id, "job.cancelled", "job", job_id, f"Cancelled job {res['job_type']}")
    return res


@router.post("/jobs/{job_id}/retry")
async def retry_processing_job(
    job_id: str,
    actor: Actor = Depends(require_writer),
    c: AppContainer = Depends(get_container),
):
    try:
        res = c.worker.replay_dead_letter(actor.workspace_id, job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    c.events.publish(actor.workspace_id, "job.requeued", "job", job_id, f"Requeued job {res['job_type']}")
    return res


# ── Explorer Operations: Rename, Versions, Text Editor ───────────────────


@router.post("/objects/{object_id}/rename")
async def rename_object(
    object_id: str,
    body: ObjectRenameRequest,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        norm_new = normalize_object_key(body.new_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    now = utcnow_iso()
    with c.db.transaction() as conn:
        obj = conn.execute(
            "SELECT * FROM objects WHERE id = ? AND workspace_id = ? AND is_deleted = 0",
            (object_id, actor.workspace_id),
        ).fetchone()
        if not obj:
            raise HTTPException(status_code=404, detail="Object not found")
        conflict = conn.execute(
            "SELECT id FROM objects WHERE bucket_id = ? AND object_key = ? AND id != ? AND is_deleted = 0",
            (obj["bucket_id"], norm_new, object_id),
        ).fetchone()
        if conflict:
            raise HTTPException(status_code=409, detail="Target object key already exists in bucket")
        conn.execute(
            "UPDATE objects SET object_key = ?, updated_at = ? WHERE id = ?",
            (norm_new, now, object_id),
        )
        conn.execute("DELETE FROM objects_fts WHERE object_id = ?", (object_id,))
        conn.execute(
            "INSERT INTO objects_fts (object_id, bucket_id, object_key, mime_type) VALUES (?, ?, ?, ?)",
            (object_id, obj["bucket_id"], norm_new, obj["mime_type"]),
        )
    c.events.publish(actor.workspace_id, "object.renamed", "object", object_id, f"Renamed to {norm_new}")
    return c.storage.get_object_record(object_id, actor.workspace_id)


@router.get("/objects/{object_id}/versions")
async def list_object_versions(
    object_id: str,
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        c.storage.get_object_record(object_id, actor.workspace_id, include_deleted=True)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    with c.db.read() as conn:
        rows = conn.execute(
            "SELECT * FROM object_versions WHERE object_id = ? ORDER BY version_number DESC",
            (object_id,),
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/objects/{object_id}/versions/{version_number}/restore")
async def restore_object_version(
    object_id: str,
    version_number: int,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        rec = c.storage.get_object_record(object_id, actor.workspace_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    with c.db.read() as conn:
        ver = conn.execute(
            "SELECT * FROM object_versions WHERE object_id = ? AND version_number = ?",
            (object_id, version_number),
        ).fetchone()
        if not ver:
            raise HTTPException(status_code=404, detail="Target version not found")
        loc = conn.execute(
            """
            SELECT * FROM object_locations
            WHERE object_id = ? AND version_id = ? AND status = 'active'
            ORDER BY created_at ASC LIMIT 1
            """,
            (object_id, ver["id"]),
        ).fetchone()
    if not loc:
        raise HTTPException(status_code=409, detail="No active replica available for target version")

    try:
        provider = c.providers.get_provider(loc["provider_id"], actor.workspace_id)
        stream = await provider.get_object(loc["physical_key"])
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stage:
            async for chunk in stream:
                stage.write(chunk)
            stage.seek(0)
            updated = await c.storage.put_object(
                workspace_id=actor.workspace_id,
                bucket_id=str(rec["bucket_id"]),
                object_key=str(rec["object_key"]),
                data=stage,
                mime_type=str(ver["mime_type"]),
                storage_class=str(rec["storage_class"]),
                provider_id=str(loc["provider_id"]),
            )
    except (ObjectNotFoundError, ProviderUnavailableError) as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    c.images.invalidate_object(object_id)
    c.events.publish(actor.workspace_id, "object.version_restored", "object", object_id, f"Restored v{version_number}")
    return updated


@router.get("/objects/{object_id}/content")
async def read_object_text(
    object_id: str,
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        rec, stream = await c.storage.open_object_stream(object_id, actor.workspace_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if int(rec["size_bytes"]) > _MAX_EDITOR_READ_BYTES:
        raise HTTPException(status_code=413, detail="Object exceeds 2 MiB inline editor limit")

    buf = bytearray()
    async for chunk in stream:
        buf.extend(chunk)
        if len(buf) > _MAX_EDITOR_READ_BYTES:
            raise HTTPException(status_code=413, detail="Object exceeds 2 MiB inline editor limit")
    try:
        text = bytes(buf).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=415, detail="Binary object cannot be edited as UTF-8 text") from exc
    return {
        "object_id": object_id,
        "object_key": rec["object_key"],
        "version_id": rec["current_version_id"],
        "mime_type": rec["mime_type"],
        "sha256": rec["sha256"],
        "content": text,
    }


@router.put("/objects/{object_id}/content")
async def write_object_text(
    object_id: str,
    body: ObjectTextUpdateRequest,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        rec = c.storage.get_object_record(object_id, actor.workspace_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    try:
        updated = await c.storage.put_object(
            workspace_id=actor.workspace_id,
            bucket_id=str(rec["bucket_id"]),
            object_key=str(rec["object_key"]),
            data=body.content.encode("utf-8"),
            mime_type=body.mime_type or str(rec["mime_type"]),
            storage_class=str(rec["storage_class"]),
            expected_version_id=body.expected_version_id,
        )
    except VersionConflictError as exc:
        latest = c.storage.get_object_record(object_id, actor.workspace_id)
        raise HTTPException(
            status_code=409,
            detail={
                "message": str(exc),
                "current_version_id": latest["current_version_id"],
                "updated_at": latest["updated_at"],
            },
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    c.images.invalidate_object(object_id)
    c.events.publish(actor.workspace_id, "object.updated", "object", object_id, f"Saved {updated['object_key']}")
    return updated


# ── Site Editor Publish & Release Comparison ─────────────────────────────


@router.post("/sites/{site_id}/files-deploy")
async def deploy_site_files_dict(
    site_id: str,
    body: SiteFilesDeployRequest,
    actor: Actor = Depends(require_scope("sites:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in body.files.items():
            clean = str(rel).replace("\\", "/").lstrip("/")
            if not clean or ".." in Path(clean).parts or "\x00" in clean:
                raise HTTPException(status_code=400, detail=f"Unsafe deployment path: {rel!r}")
            zf.writestr(clean, content.encode("utf-8"))
    try:
        dep = await asyncio.to_thread(
            lambda: c.sites.deploy_zip(
                workspace_id=actor.workspace_id,
                site_id=site_id,
                zip_bytes=buf.getvalue(),
                source_type="api",
            )
        )
    except DeploymentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    c.events.publish(actor.workspace_id, "site.deployed", "deployment", str(dep["id"]), f"Deployed site release v{dep['version_number']}")
    return dep


@router.get("/sites/{site_id}/compare")
async def compare_site_deployments(
    site_id: str,
    left_id: str = Query(...),
    right_id: str = Query(...),
    actor: Actor = Depends(require_scope("sites:read")),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        site = conn.execute("SELECT id, slug FROM sites WHERE id = ? AND workspace_id = ?", (site_id, actor.workspace_id)).fetchone()
        if not site:
            raise HTTPException(status_code=404, detail="Site not found")
        left = conn.execute("SELECT * FROM deployments WHERE id = ? AND site_id = ?", (left_id, site_id)).fetchone()
        right = conn.execute("SELECT * FROM deployments WHERE id = ? AND site_id = ?", (right_id, site_id)).fetchone()
    if not left or not right:
        raise HTTPException(status_code=404, detail="Deployment not found for comparison")

    def _list_tree(dir_str: str) -> dict[str, int]:
        root = Path(dir_str).resolve()
        if not root.is_dir():
            return {}
        return {
            p.relative_to(root).as_posix(): p.stat().st_size
            for p in root.rglob("*")
            if p.is_file()
        }

    left_files = _list_tree(left["storage_dir"])
    right_files = _list_tree(right["storage_dir"])
    added = sorted(set(right_files) - set(left_files))
    removed = sorted(set(left_files) - set(right_files))
    changed = sorted(f for f in (set(left_files) & set(right_files)) if left_files[f] != right_files[f])
    return {
        "site_id": site_id,
        "left": dict(left),
        "right": dict(right),
        "diff": {"added": added, "removed": removed, "size_changed": changed},
    }


# ── Multi-Workspace Listing, Creation & Switching ────────────────────────


@router.get("/workspaces/all")
async def list_member_workspaces(
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    if not actor.user_id:
        with c.db.read() as conn:
            rows = conn.execute("SELECT * FROM workspaces WHERE id = ?", (actor.workspace_id,)).fetchall()
        return [dict(r) for r in rows]
    with c.db.read() as conn:
        rows = conn.execute(
            """
            SELECT w.*, wm.role AS member_role
            FROM workspaces w
            JOIN workspace_members wm ON wm.workspace_id = w.id
            WHERE wm.user_id = ?
            ORDER BY w.created_at ASC
            """,
            (actor.user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/workspaces")
async def create_workspace(
    body: WorkspaceCreateRequest,
    actor: Actor = Depends(require_writer),
    c: AppContainer = Depends(get_container),
):
    if not actor.user_id:
        raise HTTPException(status_code=403, detail="User session required to create workspace")
    ws_id = str(uuid.uuid4())
    ws_slug = f"ws-{uuid.uuid4().hex[:8]}"
    now = utcnow_iso()
    quota = body.quota_bytes if (body.quota_bytes and body.quota_bytes > 0) else c.config.default_workspace_quota_bytes
    from providers.local.provider import LocalStorageProvider

    ws_storage = (c.config.storage_root / ws_id).resolve()
    ws_storage.mkdir(parents=True, exist_ok=True)
    with c.db.transaction() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, slug, name, quota_bytes, used_bytes, created_at, updated_at) VALUES (?, ?, ?, ?, 0, ?, ?)",
            (ws_id, ws_slug, body.name.strip() or "New Workspace", quota, now, now),
        )
        conn.execute(
            "INSERT INTO workspace_members (workspace_id, user_id, role, created_at) VALUES (?, ?, 'owner', ?)",
            (ws_id, actor.user_id, now),
        )
        conn.execute(
            """
            INSERT INTO storage_providers
            (id, workspace_id, name, kind, storage_class_default, config_json, encrypted_secrets, capabilities_json, is_enabled, health_status, created_at, updated_at)
            VALUES (?, ?, 'local-default', 'local', 'WARM', ?, NULL, ?, 1, 'healthy', ?, ?)
            """,
            (
                str(uuid.uuid4()),
                ws_id,
                json.dumps({"root_dir": str(ws_storage)}),
                json.dumps(LocalStorageProvider.CAPABILITIES.to_dict()),
                now,
                now,
            ),
        )
        ws = conn.execute("SELECT * FROM workspaces WHERE id = ?", (ws_id,)).fetchone()
    return dict(ws)


@router.post("/workspaces/switch")
async def switch_workspace(
    body: WorkspaceSwitchRequest,
    request: Request,
    response: Response,
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    if not actor.user_id:
        raise HTTPException(status_code=403, detail="User session required to switch workspaces")
    with c.db.read() as conn:
        mem = conn.execute(
            "SELECT w.*, wm.role AS member_role FROM workspaces w JOIN workspace_members wm ON wm.workspace_id = w.id WHERE w.id = ? AND wm.user_id = ?",
            (body.workspace_id, actor.user_id),
        ).fetchone()
    if not mem:
        raise HTTPException(status_code=403, detail="Target workspace not accessible")

    # Re-issue session or bind active workspace by updating current session/token mapping via workspace_members priority
    now = utcnow_iso()
    with c.db.transaction() as conn:
        # Promote target membership order timestamp so resolve_session_token picks it cleanly without losing memberships
        earliest = conn.execute(
            "SELECT MIN(created_at) AS min_c FROM workspace_members WHERE user_id = ?",
            (actor.user_id,),
        ).fetchone()
        base_ts = str(earliest["min_c"]) if (earliest and earliest["min_c"]) else now
        # Ensure strictly earlier created_at than any other workspace row for this user
        from datetime import datetime, timedelta

        dt = datetime.fromisoformat(base_ts.replace("Z", "+00:00")) - timedelta(seconds=1)
        new_ts = dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        conn.execute(
            "UPDATE workspace_members SET created_at = ? WHERE workspace_id = ? AND user_id = ?",
            (new_ts, body.workspace_id, actor.user_id),
        )
    c.events.publish(body.workspace_id, "workspace.switched", "workspace", body.workspace_id, f"Switched to {mem['name']}")
    return {"workspace": dict(mem), "switched": True}


# ── Registered STOWPOST Virtual Terminal Interpreter (/v1/terminal/execute) ─


@router.post("/terminal/execute")
async def terminal_execute(
    body: TerminalExecuteRequest,
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    raw_cmd = body.command.strip()
    if not raw_cmd:
        return {"exit_code": 0, "output": "", "data": None}
    try:
        tokens = shlex.split(raw_cmd)
    except ValueError as exc:
        return {"exit_code": 2, "output": f"Parse error: {exc}", "data": None}

    if tokens[0] == "stowpost":
        tokens = tokens[1:]
    if not tokens:
        return {"exit_code": 0, "output": "STOWPOST Virtual Terminal — type 'help' for commands.", "data": None}

    verb = tokens[0].lower()
    sub = tokens[1].lower() if len(tokens) > 1 else ""
    args = tokens[2:] if len(tokens) > 2 else []

    if verb == "help":
        cmds = [
            "help", "whoami", "version", "status", "health", "doctor",
            "usage", "projects [list]", "providers [list|health]", "pools [list]",
            "buckets [list|create <project_id> <name> [public|private]]",
            "files [list [bucket_id]]", "search <query>", "jobs [list]",
            "transfers [list]", "sites [list]", "deployments [list]",
            "domains [list]", "backups [list]", "logs [limit]",
        ]
        return {"exit_code": 0, "output": "Available commands:\n  " + "\n  ".join(cmds), "data": cmds}

    if verb == "version":
        return {"exit_code": 0, "output": "STOWPOST 2.1.0 (FOUNDRY Virtual Console V5)", "data": {"version": "2.1.0"}}

    if verb == "whoami":
        data = {"user_id": actor.user_id, "email": actor.email, "workspace_id": actor.workspace_id, "role": actor.role, "scopes": actor.scopes}
        return {"exit_code": 0, "output": json.dumps(data, indent=2), "data": data}

    if verb in ("health", "status"):
        db_ok = c.db.integrity_check()
        data = {
            "status": "ok" if db_ok else "degraded",
            "version": "2.1.0",
            "database": "ok" if db_ok else "error",
            "ffmpeg": bool(c.config.ffmpeg_path),
            "workspace_id": actor.workspace_id,
        }
        return {"exit_code": 0 if db_ok else 1, "output": json.dumps(data, indent=2), "data": data}

    if verb == "doctor":
        db_ok = c.db.integrity_check()
        disk = shutil.disk_usage(c.config.storage_root)
        with c.db.read() as conn:
            enabled_prov = conn.execute(
                "SELECT COUNT(*) AS cnt FROM storage_providers WHERE workspace_id = ? AND is_enabled = 1",
                (actor.workspace_id,),
            ).fetchone()["cnt"]
        findings = []
        if not db_ok:
            findings.append("Database integrity check failed")
        if not c.config.ffmpeg_path:
            findings.append("FFmpeg not found on PATH; video HLS transcoding disabled")
        if enabled_prov == 0:
            findings.append("No enabled storage provider configured in workspace")
        data = {
            "healthy": bool(db_ok and enabled_prov > 0),
            "database": "ok" if db_ok else "error",
            "enabled_providers": int(enabled_prov),
            "disk_free_bytes": int(disk.free),
            "ffmpeg": bool(c.config.ffmpeg_path),
            "findings": findings,
        }
        return {"exit_code": 0 if data["healthy"] else 1, "output": json.dumps(data, indent=2), "data": data}

    if verb in ("usage", "storage"):
        disk = shutil.disk_usage(c.config.storage_root)
        with c.db.read() as conn:
            ws = conn.execute("SELECT quota_bytes, used_bytes FROM workspaces WHERE id = ?", (actor.workspace_id,)).fetchone()
            obj_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM objects WHERE workspace_id = ? AND is_deleted = 0", (actor.workspace_id,)).fetchone()["cnt"]
        data = {
            "workspace_used_bytes": ws["used_bytes"] if ws else 0,
            "workspace_quota_bytes": ws["quota_bytes"] if ws else 0,
            "object_count": int(obj_cnt),
            "local_disk_free_bytes": int(disk.free),
            "local_disk_total_bytes": int(disk.total),
        }
        return {"exit_code": 0, "output": json.dumps(data, indent=2), "data": data}

    if verb == "projects":
        if not actor.has_scope("projects:read"):
            raise HTTPException(status_code=403, detail="Missing scope: projects:read")
        with c.db.read() as conn:
            rows = [dict(r) for r in conn.execute("SELECT id, slug, name, created_at FROM projects WHERE workspace_id = ?", (actor.workspace_id,)).fetchall()]
        return {"exit_code": 0, "output": json.dumps(rows, indent=2), "data": rows}

    if verb in ("providers", "provider"):
        if not actor.has_scope("providers:read"):
            raise HTTPException(status_code=403, detail="Missing scope: providers:read")
        with c.db.read() as conn:
            rows = [dict(r) for r in conn.execute("SELECT id, name, kind, storage_class_default, is_enabled, health_status FROM storage_providers WHERE workspace_id = ?", (actor.workspace_id,)).fetchall()]
        return {"exit_code": 0, "output": json.dumps(rows, indent=2), "data": rows}

    if verb in ("buckets", "bucket"):
        if sub == "create":
            if actor.role == "viewer" or not actor.has_scope("buckets:write"):
                raise HTTPException(status_code=403, detail="Write permission denied")
            if len(args) < 2:
                return {"exit_code": 2, "output": "Usage: buckets create <project_id> <name> [private|public]", "data": None}
            vis = args[2] if len(args) > 2 else "private"
            b = c.storage.create_bucket(actor.workspace_id, args[0], args[1], visibility=vis)
            c.events.publish(actor.workspace_id, "bucket.created", "bucket", str(b["id"]), f"Created bucket {b['name']}")
            return {"exit_code": 0, "output": json.dumps(b, indent=2), "data": b}
        if not actor.has_scope("buckets:read"):
            raise HTTPException(status_code=403, detail="Missing scope: buckets:read")
        with c.db.read() as conn:
            rows = [dict(r) for r in conn.execute("SELECT id, project_id, name, visibility, storage_class FROM buckets WHERE workspace_id = ?", (actor.workspace_id,)).fetchall()]
        return {"exit_code": 0, "output": json.dumps(rows, indent=2), "data": rows}

    if verb in ("files", "ls", "objects"):
        if not actor.has_scope("objects:read"):
            raise HTTPException(status_code=403, detail="Missing scope: objects:read")
        target_b = sub if (sub and sub != "list") else (args[0] if args else None)
        with c.db.read() as conn:
            if target_b:
                rows = [dict(r) for r in conn.execute("SELECT id, object_key, mime_type, size_bytes, storage_class, sha256 FROM objects WHERE workspace_id = ? AND bucket_id = ? AND is_deleted = 0 ORDER BY created_at DESC LIMIT 50", (actor.workspace_id, target_b)).fetchall()]
            else:
                rows = [dict(r) for r in conn.execute("SELECT id, bucket_id, object_key, mime_type, size_bytes, storage_class FROM objects WHERE workspace_id = ? AND is_deleted = 0 ORDER BY created_at DESC LIMIT 50", (actor.workspace_id,)).fetchall()]
        return {"exit_code": 0, "output": json.dumps(rows, indent=2), "data": rows}

    if verb == "search":
        if not actor.has_scope("objects:read"):
            raise HTTPException(status_code=403, detail="Missing scope: objects:read")
        q_str = " ".join(tokens[1:])
        res = SearchService(c.db).search(actor.workspace_id, q_str, limit=25)
        return {"exit_code": 0, "output": json.dumps(res, indent=2, default=str), "data": res}

    if verb in ("jobs", "transfers", "sites", "deployments", "domains", "backups", "logs", "pools"):
        table_map = {
            "jobs": ("processing_jobs", "SELECT id, job_type, status, attempts, max_attempts, error_message, created_at FROM processing_jobs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 50"),
            "transfers": ("tus_uploads", "SELECT id, object_key, upload_offset, upload_length, status, updated_at FROM tus_uploads WHERE workspace_id = ? ORDER BY updated_at DESC LIMIT 50"),
            "sites": ("sites", "SELECT id, slug, name, active_deployment_id, spa_fallback FROM sites WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 50"),
            "deployments": ("deployments", "SELECT d.id, d.site_id, d.version_number, d.status, d.file_count, d.created_at FROM deployments d JOIN sites s ON s.id = d.site_id WHERE s.workspace_id = ? ORDER BY d.created_at DESC LIMIT 50"),
            "domains": ("domains", "SELECT id, site_id, hostname, is_verified FROM domains WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 50"),
            "backups": ("backups", "SELECT id, backup_type, status, size_bytes, archive_path, created_at FROM backups WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 50"),
            "logs": ("audit_events", "SELECT id, actor_type, action, resource_type, resource_id, created_at FROM audit_events WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 50"),
            "pools": ("storage_pools", "SELECT id, name, purpose, storage_class, replication_count FROM storage_pools WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 50"),
        }
        _, sql = table_map[verb]
        with c.db.read() as conn:
            rows = [dict(r) for r in conn.execute(sql, (actor.workspace_id,)).fetchall()]
        return {"exit_code": 0, "output": json.dumps(rows, indent=2), "data": rows}

    return {"exit_code": 127, "output": f"Unknown STOWPOST command: {verb!r}. Type 'help' to list authorized commands.", "data": None}


# ── Per-User & Per-Workspace Console Preferences ─────────────────────────


@router.get("/console/preferences")
async def get_console_preferences(
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    if not actor.user_id:
        return {"mode": "workspace", "theme": "light", "density": "compact", "state": {}}
    with c.db.read() as conn:
        row = conn.execute(
            "SELECT mode, theme, density, state_json, updated_at FROM console_preferences WHERE user_id = ? AND workspace_id = ?",
            (actor.user_id, actor.workspace_id),
        ).fetchone()
    if not row:
        return {"mode": "workspace", "theme": "light", "density": "compact", "state": {}}
    return {
        "mode": row["mode"],
        "theme": row["theme"],
        "density": row["density"],
        "state": json.loads(row["state_json"] or "{}"),
        "updated_at": row["updated_at"],
    }


@router.put("/console/preferences")
async def save_console_preferences(
    body: ConsolePreferencesRequest,
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    if not actor.user_id:
        raise HTTPException(status_code=403, detail="User session required to save console preferences")
    mode = body.mode if body.mode in ("workspace", "desktop", "focus") else "workspace"
    theme = body.theme if body.theme in ("light", "dark") else "light"
    density = body.density if body.density in ("compact", "comfortable") else "compact"
    clean_state = _strip_sensitive_prefs(body.state)
    encoded = json.dumps(clean_state)
    if len(encoded.encode("utf-8")) > 256 * 1024:
        raise HTTPException(status_code=413, detail="Console workspace layout state exceeds 256 KiB")
    now = utcnow_iso()
    with c.db.transaction() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO console_preferences (user_id, workspace_id, mode, theme, density, state_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (actor.user_id, actor.workspace_id, mode, theme, density, encoded, now),
        )
    return {"mode": mode, "theme": theme, "density": density, "state": clean_state, "updated_at": now}
