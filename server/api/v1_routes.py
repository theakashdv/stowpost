"""STOWPOST versioned REST API (/v1) — hardened & extended for v2.0 Foundry."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from core.deployments.sites import DeploymentError
from core.metadata.db import utcnow_iso
from core.permissions.auth import Actor, hash_password, sha256_hex
from core.storage.base import (
    ObjectNotFoundError,
    ProviderRateLimitError,
    ProviderUnavailableError,
    StorageClass,
    VersionConflictError,
)
from core.storage.service import normalize_object_key
from providers.local.provider import LocalStorageProvider
from providers.s3.provider import S3StorageProvider
from providers.telegram.provider import TelegramStorageProvider, normalize_peer_target, normalize_phone_number
from server.api.deps import get_container, require_actor, require_admin, require_scope, require_writer
from server.api.state import AppContainer
from server.gateway.routes import stream_object_delivery_response

router = APIRouter(prefix="/v1", tags=["v1"])


def _escape_like(prefix: str) -> str:
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\r\n"\\]', "_", name.rsplit("/", 1)[-1]).strip()
    return cleaned or "download"


class SetupRequest(BaseModel):
    email: str
    display_name: str = "Administrator"
    password: str = Field(min_length=8)
    workspace_name: str = "Default Workspace"


class LoginRequest(BaseModel):
    email: str
    password: str


class ApiKeyCreateRequest(BaseModel):
    name: str
    scopes: list[str] = Field(default_factory=lambda: ["*"])
    expires_in_days: int | None = None


class ProjectCreateRequest(BaseModel):
    name: str
    slug: str
    description: str = ""


class ProviderCreateRequest(BaseModel):
    name: str
    kind: str  # local | s3 | r2 | telegram
    storage_class_default: str = "WARM"
    config: dict[str, object] = Field(default_factory=dict)
    secrets: dict[str, object] = Field(default_factory=dict)
    telegram_auth_challenge_id: str | None = None


class ProviderUpdateRequest(BaseModel):
    name: str | None = None
    storage_class_default: str | None = None
    is_enabled: bool | None = None
    config: dict[str, object] | None = None
    secrets: dict[str, object] | None = None
    telegram_auth_challenge_id: str | None = None


class TelegramAuthStartRequest(BaseModel):
    api_id: int
    api_hash: str
    phone: str


class TelegramAuthVerifyRequest(BaseModel):
    challenge_id: str
    code: str | None = None
    password: str | None = None


class BucketCreateRequest(BaseModel):
    project_id: str
    name: str
    visibility: str = "private"
    storage_class: str = "WARM"
    default_provider_id: str | None = None
    quota_bytes: int | None = None
    versioning_enabled: bool = True


class BucketUpdateRequest(BaseModel):
    default_provider_id: str | None = None
    visibility: str | None = None
    storage_class: str | None = None


class SignedUrlRequest(BaseModel):
    expires_in_seconds: int = 300
    action: str = "read"


class ShareCreateRequest(BaseModel):
    object_id: str
    password: str | None = None
    expires_in_seconds: int | None = 900
    max_downloads: int | None = None


class MigrateObjectRequest(BaseModel):
    target_provider_id: str
    keep_source: bool = False


class CopyObjectRequest(BaseModel):
    target_bucket_id: str
    target_key: str


class SiteCreateRequest(BaseModel):
    project_id: str
    slug: str
    name: str
    spa_fallback: bool = True
    not_found_page: str = "404.html"


class DomainCreateRequest(BaseModel):
    hostname: str


class DomainVerifyRequest(BaseModel):
    token: str | None = None


class SyncMappingCreateRequest(BaseModel):
    bucket_id: str
    local_path: str
    remote_prefix: str = ""
    direction: str = "bidirectional"
    exclusions: list[str] = Field(default_factory=list)


class ConflictResolveRequest(BaseModel):
    resolution: str  # keep_local | keep_remote | keep_both | skip | review_later


class MultipartInitRequest(BaseModel):
    bucket_id: str
    object_key: str
    mime_type: str = "application/octet-stream"


class MultipartCompleteRequest(BaseModel):
    parts: list[dict[str, object]]


class RestoreBackupRequest(BaseModel):
    archive_path: str
    target_dir: str


def _audit(c: AppContainer, actor: Actor | None, action: str, resource_type: str, resource_id: str, detail: dict | None = None) -> None:
    with c.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO audit_events (id, workspace_id, actor_id, actor_type, action, resource_type, resource_id, detail_json, request_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
            """,
            (
                str(uuid.uuid4()),
                actor.workspace_id if actor else None,
                actor.user_id if actor else None,
                actor.auth_kind if actor else "system",
                action,
                resource_type,
                resource_id,
                json.dumps(detail or {}),
                utcnow_iso(),
            ),
        )


# ── Health & Settings ───────────────────────────────────────────────────


@router.get("/health")
async def health(c: AppContainer = Depends(get_container)):
    db_ok = c.db.integrity_check()
    return {
        "status": "ok" if db_ok else "degraded",
        "version": "2.1.0",
        "codename": "FOUNDRY",
        "needs_setup": c.auth.needs_setup(),
        "database": "ok" if db_ok else "error",
        "ffmpeg_available": bool(c.config.ffmpeg_path),
        "ffprobe_available": bool(c.config.ffprobe_path),
    }


@router.get("/settings")
async def get_settings(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    return {
        "base_domain": c.config.base_domain,
        "sites_base_domain": c.config.sites_base_domain,
        "max_upload_bytes": c.config.max_upload_bytes,
        "max_image_pixels": c.config.max_image_pixels,
        "max_image_dimension": c.config.max_image_dimension,
        "allow_telegram_public_serving": c.config.allow_telegram_public_serving,
        "ttl_defaults": {
            "image_preview": c.config.ttl_image_preview_sec,
            "incomplete_upload": c.config.ttl_incomplete_upload_sec,
            "generated_doc": c.config.ttl_generated_doc_sec,
            "build_artifact": c.config.ttl_build_artifact_sec,
            "share_link": c.config.ttl_share_link_sec,
        },
    }


# ── Auth, Users & Workspaces ────────────────────────────────────────────


@router.post("/auth/setup")
async def first_run_setup(body: SetupRequest, request: Request, response: Response, c: AppContainer = Depends(get_container)):
    if not c.auth.needs_setup():
        raise HTTPException(status_code=409, detail="Initial administrator setup already completed")
    try:
        created = await asyncio.to_thread(
            lambda: c.auth.create_user(
                email=body.email,
                display_name=body.display_name,
                password=body.password,
                role="admin",
                workspace_name=body.workspace_name,
                quota_bytes=c.config.default_workspace_quota_bytes,
                local_storage_root=c.config.storage_root,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    token, session_info = await asyncio.to_thread(c.auth.authenticate_password, body.email, body.password, "setup")
    response.set_cookie(
        "stowpost_session",
        token,
        httponly=True,
        samesite="lax",
        secure=(request.url.scheme == "https"),
    )
    return {"user": created, "token": token, "session": session_info}


@router.post("/auth/login")
async def login(body: LoginRequest, request: Request, response: Response, c: AppContainer = Depends(get_container)):
    try:
        token, session_info = await asyncio.to_thread(
            c.auth.authenticate_password, body.email, body.password, request.headers.get("user-agent", "")
        )
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    response.set_cookie(
        "stowpost_session",
        token,
        httponly=True,
        samesite="lax",
        secure=(request.url.scheme == "https"),
    )
    return {"token": token, "session": session_info}


@router.post("/auth/logout")
async def logout(request: Request, response: Response, c: AppContainer = Depends(get_container)):
    token = request.cookies.get("stowpost_session")
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    if token:
        c.auth.revoke_session(token)
    response.delete_cookie("stowpost_session")
    return {"status": "logged_out"}


@router.get("/auth/me")
async def auth_me(actor: Actor = Depends(require_actor)):
    return {
        "user_id": actor.user_id,
        "email": actor.email,
        "workspace_id": actor.workspace_id,
        "role": actor.role,
        "auth_kind": actor.auth_kind,
        "scopes": actor.scopes,
    }


@router.post("/auth/api-keys")
async def create_api_key(body: ApiKeyCreateRequest, actor: Actor = Depends(require_writer), c: AppContainer = Depends(get_container)):
    if not actor.user_id:
        raise HTTPException(status_code=403, detail="User context required")
    key = c.auth.create_api_key(
        workspace_id=actor.workspace_id,
        user_id=actor.user_id,
        name=body.name,
        scopes=body.scopes,
        expires_in_days=body.expires_in_days,
    )
    _audit(c, actor, "api_key.create", "api_key", str(key["id"]))
    return key


@router.get("/auth/api-keys")
async def list_api_keys(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            "SELECT id, name, key_prefix, scopes_json, expires_at, revoked_at, last_used_at, created_at FROM api_keys WHERE workspace_id = ? ORDER BY created_at DESC",
            (actor.workspace_id,),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "key_prefix": r["key_prefix"],
            "scopes": json.loads(r["scopes_json"]),
            "expires_at": r["expires_at"],
            "revoked_at": r["revoked_at"],
            "last_used_at": r["last_used_at"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]


@router.delete("/auth/api-keys/{key_id}")
async def revoke_api_key(key_id: str, actor: Actor = Depends(require_writer), c: AppContainer = Depends(get_container)):
    with c.db.transaction() as conn:
        cur = conn.execute(
            "UPDATE api_keys SET revoked_at = ? WHERE id = ? AND workspace_id = ?",
            (utcnow_iso(), key_id, actor.workspace_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="API key not found")
    return {"status": "revoked", "id": key_id}


@router.get("/users")
async def list_users(actor: Actor = Depends(require_admin), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute("SELECT id, email, display_name, role, is_active, created_at FROM users ORDER BY created_at ASC").fetchall()
    return [dict(r) for r in rows]


@router.get("/workspaces")
async def list_workspaces(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute("SELECT * FROM workspaces WHERE id = ?", (actor.workspace_id,)).fetchall()
    return [dict(r) for r in rows]


@router.post("/workspaces/reconcile-quota")
async def reconcile_quota(actor: Actor = Depends(require_writer), c: AppContainer = Depends(get_container)):
    return c.storage.reconcile_quota(actor.workspace_id)


# ── Projects & Storage Providers ────────────────────────────────────────


@router.post("/projects")
async def create_project(body: ProjectCreateRequest, actor: Actor = Depends(require_scope("projects:write", write=True)), c: AppContainer = Depends(get_container)):
    try:
        proj = c.storage.create_project(actor.workspace_id, body.name, body.slug, body.description)
        _audit(c, actor, "project.create", "project", str(proj["id"]))
        return proj
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        if "UNIQUE" in str(exc):
            raise HTTPException(status_code=409, detail="Project slug already exists")
        raise


@router.get("/projects")
async def list_projects(actor: Actor = Depends(require_scope("projects:read")), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            "SELECT * FROM projects WHERE workspace_id = ? ORDER BY created_at DESC", (actor.workspace_id,)
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/providers")
async def create_provider(body: ProviderCreateRequest, actor: Actor = Depends(require_scope("providers:write", write=True)), c: AppContainer = Depends(get_container)):
    kind = body.kind.strip().lower()
    if kind not in ("local", "s3", "r2", "telegram", "webdav"):
        raise HTTPException(status_code=400, detail="Unsupported provider kind")
    StorageClass(body.storage_class_default)

    cfg = dict(body.config)
    secret_payload = dict(body.secrets)
    initial_health_status = "unknown"
    initial_health_detail: str | None = None

    if kind == "local":
        requested_root = cfg.get("root_dir")
        if requested_root and actor.role != "admin":
            raise HTTPException(status_code=403, detail="Only administrators may specify custom host root_dir paths")
        root = Path(
            str(requested_root or (c.config.storage_root / actor.workspace_id / f"local-{uuid.uuid4().hex[:6]}"))
        ).resolve()
        root.mkdir(parents=True, exist_ok=True)
        cfg["root_dir"] = str(root)
        caps = LocalStorageProvider.CAPABILITIES.to_dict()
    elif kind in ("s3", "r2"):
        if not cfg.get("endpoint_url") or not cfg.get("bucket"):
            raise HTTPException(status_code=400, detail="S3/R2 providers require endpoint_url and bucket")
        caps = S3StorageProvider.CAPABILITIES.to_dict()
    elif kind == "telegram":
        if body.telegram_auth_challenge_id:
            try:
                api_id, api_hash, phone, session_string = c.telegram_auth.consume_authorized(
                    body.telegram_auth_challenge_id
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            cfg["api_id"] = api_id
            cfg["phone"] = phone
            secret_payload["api_hash"] = api_hash
            secret_payload["session_string"] = session_string
            initial_health_status = "healthy"
            initial_health_detail = f"Authenticated via Telegram OTP -> peer {normalize_peer_target(str(cfg.get('peer_id') or 'me'))}"
        elif cfg.get("phone"):
            try:
                cfg["phone"] = normalize_phone_number(str(cfg["phone"]))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        cfg["peer_id"] = normalize_peer_target(str(cfg.get("peer_id") or "me"))
        caps = TelegramStorageProvider(
            allow_public_serving=bool(cfg.get("allow_public_serving", False))
        ).capabilities.to_dict()
    else:
        caps = {"provider_kind": kind}

    pid = str(uuid.uuid4())
    now = utcnow_iso()
    sealed = c.secrets.seal(secret_payload) if secret_payload else None
    with c.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO storage_providers
            (id, workspace_id, name, kind, storage_class_default, config_json, encrypted_secrets, capabilities_json, is_enabled, health_status, health_detail, last_checked_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                actor.workspace_id,
                body.name.strip(),
                kind,
                body.storage_class_default,
                json.dumps(cfg),
                sealed,
                json.dumps(caps),
                initial_health_status,
                initial_health_detail,
                now if initial_health_detail else None,
                now,
                now,
            ),
        )
    _audit(c, actor, "provider.create", "storage_provider", pid, {"kind": kind})
    return {
        "id": pid,
        "name": body.name.strip(),
        "kind": kind,
        "storage_class_default": body.storage_class_default,
        "capabilities": caps,
        "config": cfg,
        "health_status": initial_health_status,
        "health_detail": initial_health_detail,
        "created_at": now,
    }


@router.post("/providers/telegram/auth/start")
async def start_telegram_auth(
    body: TelegramAuthStartRequest,
    actor: Actor = Depends(require_scope("providers:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return await c.telegram_auth.start_auth(
            api_id=body.api_id,
            api_hash=body.api_hash,
            phone=body.phone,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ProviderRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.post("/providers/telegram/auth/verify")
async def verify_telegram_auth(
    body: TelegramAuthVerifyRequest,
    actor: Actor = Depends(require_scope("providers:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return await c.telegram_auth.verify_auth(
            challenge_id=body.challenge_id,
            code=body.code,
            password=body.password,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ProviderRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get("/providers/{provider_id}/telegram/channels")
async def list_provider_telegram_channels(
    provider_id: str,
    actor: Actor = Depends(require_scope("providers:read")),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        row = conn.execute(
            "SELECT * FROM storage_providers WHERE id = ? AND workspace_id = ?",
            (provider_id, actor.workspace_id),
        ).fetchone()
    if not row or row["kind"] != "telegram":
        raise HTTPException(status_code=404, detail="Telegram provider not found")
    cfg = json.loads(row["config_json"])
    creds = c.secrets.unseal(row["encrypted_secrets"]) if row["encrypted_secrets"] else {}
    api_id = cfg.get("api_id")
    api_hash = str(creds.get("api_hash", ""))
    session_string = str(creds.get("session_string", ""))
    if not api_id or not api_hash or not session_string:
        raise HTTPException(status_code=400, detail="Provider has no authenticated Telegram session")
    try:
        dialogs = await c.telegram_auth.list_provider_dialogs(
            api_id=int(api_id), api_hash=api_hash, session_string=session_string
        )
        return {"provider_id": provider_id, "current_peer_id": cfg.get("peer_id", "me"), "dialogs": dialogs}
    except ProviderRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.patch("/providers/{provider_id}")
async def update_provider(
    provider_id: str,
    body: ProviderUpdateRequest,
    actor: Actor = Depends(require_scope("providers:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        row = conn.execute(
            "SELECT * FROM storage_providers WHERE id = ? AND workspace_id = ?",
            (provider_id, actor.workspace_id),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Provider not found")

    cfg = json.loads(row["config_json"])
    existing_secrets = c.secrets.unseal(row["encrypted_secrets"]) if row["encrypted_secrets"] else {}
    caps = json.loads(row["capabilities_json"])

    new_name = body.name.strip() if body.name is not None else row["name"]
    new_class = body.storage_class_default or row["storage_class_default"]
    StorageClass(new_class)
    new_enabled = int(body.is_enabled) if body.is_enabled is not None else int(row["is_enabled"])

    if body.config:
        cfg.update(body.config)
    if body.secrets:
        existing_secrets.update(body.secrets)

    if row["kind"] == "telegram":
        if body.telegram_auth_challenge_id:
            try:
                api_id, api_hash, phone, session_string = c.telegram_auth.consume_authorized(
                    body.telegram_auth_challenge_id
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            cfg["api_id"] = api_id
            cfg["phone"] = phone
            existing_secrets["api_hash"] = api_hash
            existing_secrets["session_string"] = session_string
        cfg["peer_id"] = normalize_peer_target(str(cfg.get("peer_id") or "me"))
        caps = TelegramStorageProvider(
            allow_public_serving=bool(cfg.get("allow_public_serving", False))
        ).capabilities.to_dict()

    now = utcnow_iso()
    sealed = c.secrets.seal(existing_secrets) if existing_secrets else None
    with c.db.transaction() as conn:
        conn.execute(
            """
            UPDATE storage_providers
            SET name = ?, storage_class_default = ?, is_enabled = ?, config_json = ?, encrypted_secrets = ?, capabilities_json = ?, updated_at = ?
            WHERE id = ? AND workspace_id = ?
            """,
            (new_name, new_class, new_enabled, json.dumps(cfg), sealed, json.dumps(caps), now, provider_id, actor.workspace_id),
        )
    _audit(c, actor, "provider.update", "storage_provider", provider_id, {"kind": row["kind"]})
    return {
        "id": provider_id,
        "name": new_name,
        "kind": row["kind"],
        "storage_class_default": new_class,
        "is_enabled": bool(new_enabled),
        "config": cfg,
        "capabilities": caps,
    }


@router.delete("/providers/{provider_id}")
async def delete_provider(
    provider_id: str,
    actor: Actor = Depends(require_scope("providers:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        row = conn.execute(
            "SELECT id, name, kind FROM storage_providers WHERE id = ? AND workspace_id = ?",
            (provider_id, actor.workspace_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Provider not found")
        bucket_refs = conn.execute(
            "SELECT COUNT(*) AS cnt FROM buckets WHERE workspace_id = ? AND default_provider_id = ?",
            (actor.workspace_id, provider_id),
        ).fetchone()["cnt"]
        sole_copy_count = conn.execute(
            """
            SELECT COUNT(DISTINCT ol.object_id) AS cnt
            FROM object_locations ol
            JOIN objects o ON o.id = ol.object_id
            WHERE ol.provider_id = ? AND ol.status = 'active' AND o.is_deleted = 0
              AND NOT EXISTS (
                  SELECT 1 FROM object_locations other
                  WHERE other.object_id = ol.object_id
                    AND other.version_id = ol.version_id
                    AND other.status = 'active'
                    AND other.provider_id != ?
              )
            """,
            (provider_id, provider_id),
        ).fetchone()["cnt"]
    if bucket_refs > 0 or sole_copy_count > 0:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot remove '{row['name']}': {bucket_refs} bucket(s) default to it and "
                f"{sole_copy_count} object(s) hold their only active replica on this provider. Migrate first."
            ),
        )
    with c.db.transaction() as conn:
        conn.execute("DELETE FROM object_locations WHERE provider_id = ?", (provider_id,))
        conn.execute("DELETE FROM storage_providers WHERE id = ? AND workspace_id = ?", (provider_id, actor.workspace_id))
    _audit(c, actor, "provider.delete", "storage_provider", provider_id, {"name": row["name"]})
    return {"deleted": True, "provider_id": provider_id}


@router.get("/providers")
async def list_providers(actor: Actor = Depends(require_scope("providers:read")), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            "SELECT id, name, kind, storage_class_default, config_json, capabilities_json, is_enabled, health_status, health_detail, last_checked_at, created_at FROM storage_providers WHERE workspace_id = ?",
            (actor.workspace_id,),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "kind": r["kind"],
            "storage_class_default": r["storage_class_default"],
            "config": json.loads(r["config_json"]),
            "capabilities": json.loads(r["capabilities_json"]),
            "is_enabled": bool(r["is_enabled"]),
            "health_status": r["health_status"],
            "health_detail": r["health_detail"],
            "last_checked_at": r["last_checked_at"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]


@router.post("/providers/{provider_id}/test")
async def test_provider_health(provider_id: str, actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    try:
        provider = c.providers.get_provider(provider_id, actor.workspace_id)
        h = await provider.check_health()
        usage = await provider.get_usage()
    except ProviderUnavailableError as exc:
        h_status, h_detail, latency = "unavailable", str(exc), 0.0
        usage_dict = {"used_bytes": 0, "available_bytes": None, "object_count": 0}
    else:
        h_status, h_detail, latency = h.status, h.detail, h.latency_ms
        usage_dict = {"used_bytes": usage.used_bytes, "available_bytes": usage.available_bytes, "object_count": usage.object_count}

    now = utcnow_iso()
    with c.db.transaction() as conn:
        conn.execute(
            "UPDATE storage_providers SET health_status = ?, health_detail = ?, last_checked_at = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (h_status, h_detail, now, now, provider_id, actor.workspace_id),
        )
    return {"provider_id": provider_id, "status": h_status, "detail": h_detail, "latency_ms": latency, "usage": usage_dict}


# ── Buckets ─────────────────────────────────────────────────────────────


@router.post("/buckets")
async def create_bucket(body: BucketCreateRequest, actor: Actor = Depends(require_scope("buckets:write", write=True)), c: AppContainer = Depends(get_container)):
    try:
        b = c.storage.create_bucket(
            workspace_id=actor.workspace_id,
            project_id=body.project_id,
            name=body.name,
            visibility=body.visibility,
            storage_class=body.storage_class,
            default_provider_id=body.default_provider_id,
            quota_bytes=body.quota_bytes,
            versioning_enabled=body.versioning_enabled,
        )
        _audit(c, actor, "bucket.create", "bucket", str(b["id"]))
        return b
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        if "UNIQUE" in str(exc):
            raise HTTPException(status_code=409, detail="Bucket name already exists")
        raise


@router.patch("/buckets/{bucket_id}")
async def update_bucket(
    bucket_id: str,
    body: BucketUpdateRequest,
    actor: Actor = Depends(require_scope("buckets:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        existing = conn.execute(
            "SELECT * FROM buckets WHERE id = ? AND workspace_id = ?", (bucket_id, actor.workspace_id)
        ).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Bucket not found")

    new_provider = body.default_provider_id or existing["default_provider_id"]
    new_vis = body.visibility or existing["visibility"]
    new_class = body.storage_class or existing["storage_class"]
    if new_vis not in ("public", "private"):
        raise HTTPException(status_code=400, detail="Visibility must be 'public' or 'private'")
    StorageClass(new_class)

    with c.db.read() as conn:
        prow = conn.execute(
            "SELECT id, is_enabled FROM storage_providers WHERE id = ? AND workspace_id = ?",
            (new_provider, actor.workspace_id),
        ).fetchone()
        if not prow or not prow["is_enabled"]:
            raise HTTPException(status_code=400, detail="Selected target provider is unavailable")

    now = utcnow_iso()
    with c.db.transaction() as conn:
        conn.execute(
            "UPDATE buckets SET default_provider_id = ?, visibility = ?, storage_class = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
            (new_provider, new_vis, new_class, now, bucket_id, actor.workspace_id),
        )
    _audit(c, actor, "bucket.update", "bucket", bucket_id, {"default_provider_id": new_provider, "visibility": new_vis})
    return {
        "id": bucket_id,
        "default_provider_id": new_provider,
        "visibility": new_vis,
        "storage_class": new_class,
        "updated_at": now,
    }


@router.post("/buckets/{bucket_id}/migrate")
async def migrate_bucket_objects(
    bucket_id: str,
    body: MigrateObjectRequest,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        bucket = conn.execute(
            "SELECT id FROM buckets WHERE id = ? AND workspace_id = ?", (bucket_id, actor.workspace_id)
        ).fetchone()
        if not bucket:
            raise HTTPException(status_code=404, detail="Bucket not found")
        obj_rows = conn.execute(
            "SELECT id, object_key FROM objects WHERE bucket_id = ? AND workspace_id = ? AND is_deleted = 0",
            (bucket_id, actor.workspace_id),
        ).fetchall()

    migrated: list[str] = []
    failed: list[dict[str, str]] = []
    for row in obj_rows:
        try:
            await c.storage.migrate_object_provider(
                workspace_id=actor.workspace_id,
                object_id=row["id"],
                target_provider_id=body.target_provider_id,
                keep_source=body.keep_source,
            )
            migrated.append(row["id"])
        except Exception as exc:
            failed.append({"object_id": row["id"], "object_key": row["object_key"], "error": str(exc)})
    _audit(
        c,
        actor,
        "bucket.migrate",
        "bucket",
        bucket_id,
        {"target_provider_id": body.target_provider_id, "migrated_count": len(migrated), "failed_count": len(failed)},
    )
    return {"bucket_id": bucket_id, "migrated_count": len(migrated), "failed": failed}


@router.get("/buckets")
async def list_buckets(actor: Actor = Depends(require_scope("buckets:read")), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            """
            SELECT b.*, COALESCE(SUM(CASE WHEN o.is_deleted = 0 THEN o.size_bytes ELSE 0 END), 0) AS used_bytes,
                   COUNT(CASE WHEN o.is_deleted = 0 THEN 1 END) AS object_count
            FROM buckets b
            LEFT JOIN objects o ON o.bucket_id = b.id
            WHERE b.workspace_id = ?
            GROUP BY b.id
            ORDER BY b.created_at DESC
            """,
            (actor.workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]


# ── Objects, Files, Uploads, Downloads, Temp ────────────────────────────


@router.post("/objects")
@router.post("/files")
async def upload_object(
    bucket_id: str = Form(...),
    object_key: str | None = Form(default=None),
    storage_class: str | None = Form(default=None),
    provider_id: str | None = Form(default=None),
    ttl_seconds: int | None = Form(default=None),
    expected_version_id: str | None = Form(default=None),
    file: UploadFile = File(...),
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    key = object_key or file.filename or f"upload-{uuid.uuid4().hex[:8]}"
    try:
        record = await c.storage.put_object(
            workspace_id=actor.workspace_id,
            bucket_id=bucket_id,
            object_key=key,
            data=file.file,
            mime_type=file.content_type,
            storage_class=storage_class,
            provider_id=provider_id,
            ttl_seconds=ttl_seconds,
            expected_version_id=expected_version_id,
        )
        c.images.invalidate_object(str(record["id"]))
        _audit(c, actor, "object.upload", "object", str(record["id"]))
        c.events.publish(actor.workspace_id, "object.uploaded", "object", str(record["id"]), f"Uploaded {record['object_key']}")
        return record
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except VersionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.post("/temp")
async def upload_temp_object(
    bucket_id: str = Form(...),
    object_key: str | None = Form(default=None),
    ttl_seconds: int = Form(default=3600),
    category: str = Form(default="temporary_upload"),
    file: UploadFile = File(...),
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    if ttl_seconds < 1:
        raise HTTPException(status_code=400, detail="ttl_seconds must be positive")
    key = object_key or f"temp/{uuid.uuid4().hex[:8]}-{file.filename or 'object'}"
    record = await c.storage.put_object(
        workspace_id=actor.workspace_id,
        bucket_id=bucket_id,
        object_key=key,
        data=file.file,
        mime_type=file.content_type,
        storage_class="TEMP",
        ttl_seconds=ttl_seconds,
        temp_category=category,
    )
    return record


@router.post("/temp/gc")
async def trigger_temp_gc(actor: Actor = Depends(require_writer), c: AppContainer = Depends(get_container)):
    return await c.gc.collect_expired()


@router.get("/objects")
@router.get("/files")
async def list_objects(
    bucket_id: str | None = Query(default=None),
    prefix: str = Query(default=""),
    q: str = Query(default=""),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    include_deleted: bool = Query(default=False),
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    now = utcnow_iso()
    clauses = ["workspace_id = ?", "(expires_at IS NULL OR expires_at > ?)"]
    params: list[object] = [actor.workspace_id, now]
    if not include_deleted:
        clauses.append("is_deleted = 0")
    if bucket_id:
        clauses.append("bucket_id = ?")
        params.append(bucket_id)
    if prefix:
        clauses.append("object_key LIKE ? ESCAPE '\\'")
        params.append(_escape_like(prefix.lstrip("/")))
    if q:
        clauses.append("id IN (SELECT object_id FROM objects_fts WHERE objects_fts MATCH ?)")
        safe_q = '"' + q.replace('"', '""') + '"*'
        params.append(safe_q)
    if cursor:
        clauses.append("created_at < ?")
        params.append(cursor)

    where_sql = " AND ".join(clauses)
    with c.db.read() as conn:
        rows = conn.execute(
            f"SELECT * FROM objects WHERE {where_sql} ORDER BY created_at DESC LIMIT ?",
            (*params, limit + 1),
        ).fetchall()
    has_more = len(rows) > limit
    items = [dict(r) for r in rows[:limit]]
    next_cursor = items[-1]["created_at"] if has_more and items else None
    return {"items": items, "next_cursor": next_cursor, "has_more": has_more}


@router.get("/objects/{object_id}")
@router.get("/files/{object_id}")
async def get_object_meta(object_id: str, actor: Actor = Depends(require_scope("objects:read")), c: AppContainer = Depends(get_container)):
    try:
        return c.storage.get_object_record(object_id, actor.workspace_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.head("/objects/{object_id}/download")
@router.head("/downloads/{object_id}")
@router.get("/objects/{object_id}/download")
@router.get("/downloads/{object_id}")
async def download_object(
    object_id: str,
    request: Request,
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        record = c.storage.get_object_record(object_id, actor.workspace_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    filename = _safe_filename(str(record["object_key"]))
    return await stream_object_delivery_response(
        c=c,
        record=record,
        request=request,
        cache_control="private, max-age=60",
        content_disposition=f'attachment; filename="{filename}"',
    )


@router.post("/objects/{object_id}/copy")
async def copy_object(
    object_id: str, body: CopyObjectRequest, actor: Actor = Depends(require_scope("objects:write", write=True)), c: AppContainer = Depends(get_container)
):
    try:
        record, stream = await c.storage.open_object_stream(object_id, actor.workspace_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stage:
        async for chunk in stream:
            stage.write(chunk)
        stage.seek(0)
        return await c.storage.put_object(
            workspace_id=actor.workspace_id,
            bucket_id=body.target_bucket_id,
            object_key=body.target_key,
            data=stage,
            mime_type=str(record["mime_type"]),
        )


@router.post("/objects/{object_id}/migrate")
async def migrate_object(
    object_id: str, body: MigrateObjectRequest, actor: Actor = Depends(require_scope("objects:write", write=True)), c: AppContainer = Depends(get_container)
):
    try:
        return await c.storage.migrate_object_provider(
            workspace_id=actor.workspace_id,
            object_id=object_id,
            target_provider_id=body.target_provider_id,
            keep_source=body.keep_source,
        )
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/objects/{object_id}/signed-url")
async def create_signed_url(
    object_id: str, body: SignedUrlRequest, actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)
):
    try:
        c.storage.get_object_record(object_id, actor.workspace_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    token, exp = c.secrets.sign_token("object", object_id, body.action, body.expires_in_seconds)
    return {
        "object_id": object_id,
        "token": token,
        "expires_at_unix": exp,
        "image_url": f"/images/{object_id}?token={token}",
        "video_url": f"/videos/{object_id}?token={token}",
    }


@router.delete("/objects/{object_id}")
@router.delete("/files/{object_id}")
async def delete_object(object_id: str, actor: Actor = Depends(require_scope("objects:write", write=True)), c: AppContainer = Depends(get_container)):
    try:
        c.storage.soft_delete_object(actor.workspace_id, object_id)
        c.images.invalidate_object(object_id)
        _audit(c, actor, "object.delete", "object", object_id)
        c.events.publish(actor.workspace_id, "object.deleted", "object", object_id, f"Moved object {object_id[:8]} to trash")
        return {"status": "deleted", "id": object_id}
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/objects/{object_id}/restore")
async def restore_object(object_id: str, actor: Actor = Depends(require_scope("objects:write", write=True)), c: AppContainer = Depends(get_container)):
    try:
        return c.storage.restore_object(actor.workspace_id, object_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── Multipart Uploads (/v1/uploads) ─────────────────────────────────────


@router.post("/uploads/multipart")
async def init_multipart(body: MultipartInitRequest, actor: Actor = Depends(require_scope("objects:write", write=True)), c: AppContainer = Depends(get_container)):
    try:
        norm_key = normalize_object_key(body.object_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    with c.db.read() as conn:
        bucket = conn.execute(
            "SELECT * FROM buckets WHERE id = ? AND workspace_id = ?", (body.bucket_id, actor.workspace_id)
        ).fetchone()
        if not bucket:
            raise HTTPException(status_code=404, detail="Bucket not found")
    provider = c.providers.get_provider(bucket["default_provider_id"], actor.workspace_id)
    up_id = await provider.initiate_multipart_upload(norm_key)
    now = utcnow_iso()
    exp = (datetime.now(timezone.utc) + timedelta(seconds=c.config.ttl_incomplete_upload_sec)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    with c.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO multipart_uploads (id, workspace_id, bucket_id, provider_id, object_key, mime_type, storage_class, provider_upload_id, status, expires_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'initiated', ?, ?, ?)
            """,
            (up_id, actor.workspace_id, body.bucket_id, bucket["default_provider_id"], norm_key, body.mime_type, bucket["storage_class"], up_id, exp, now, now),
        )
    return {"upload_id": up_id, "bucket_id": body.bucket_id, "object_key": norm_key, "expires_at": exp}


@router.put("/uploads/multipart/{upload_id}/parts/{part_number}")
async def upload_multipart_part(
    upload_id: str,
    part_number: int,
    file: UploadFile = File(...),
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        up = conn.execute(
            "SELECT * FROM multipart_uploads WHERE id = ? AND workspace_id = ? AND status = 'initiated'",
            (upload_id, actor.workspace_id),
        ).fetchone()
        if not up:
            raise HTTPException(status_code=404, detail="Multipart upload not found")
    data = await file.read()
    provider = c.providers.get_provider(up["provider_id"], actor.workspace_id)
    meta = await provider.upload_part(up["object_key"], upload_id, part_number, data)
    with c.db.transaction() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO multipart_parts (upload_id, part_number, size_bytes, sha256, etag, staging_path, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (upload_id, part_number, meta.size_bytes, meta.sha256 or "", meta.etag or "", meta.physical_key, utcnow_iso()),
        )
    return {"part_number": part_number, "size_bytes": meta.size_bytes, "etag": meta.etag, "sha256": meta.sha256}


@router.post("/uploads/multipart/{upload_id}/complete")
async def complete_multipart(
    upload_id: str, body: MultipartCompleteRequest, actor: Actor = Depends(require_scope("objects:write", write=True)), c: AppContainer = Depends(get_container)
):
    with c.db.read() as conn:
        up = conn.execute(
            "SELECT * FROM multipart_uploads WHERE id = ? AND workspace_id = ? AND status = 'initiated'",
            (upload_id, actor.workspace_id),
        ).fetchone()
        if not up:
            raise HTTPException(status_code=404, detail="Multipart upload not found")
    provider = c.providers.get_provider(up["provider_id"], actor.workspace_id)
    try:
        parts = [(int(p["part_number"]), str(p.get("etag", ""))) for p in body.parts]
    except (KeyError, ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid multipart parts list")
    await provider.complete_multipart_upload(up["object_key"], upload_id, parts)
    stream = await provider.get_object(up["object_key"])
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stage:
        async for chunk in stream:
            stage.write(chunk)
        stage.seek(0)
        await provider.delete_object(up["object_key"])
        record = await c.storage.put_object(
            workspace_id=actor.workspace_id,
            bucket_id=up["bucket_id"],
            object_key=up["object_key"],
            data=stage,
            mime_type=up["mime_type"],
            provider_id=up["provider_id"],
        )
    with c.db.transaction() as conn:
        conn.execute("UPDATE multipart_uploads SET status = 'completed', updated_at = ? WHERE id = ?", (utcnow_iso(), upload_id))
    return record


@router.delete("/uploads/multipart/{upload_id}")
async def abort_multipart(upload_id: str, actor: Actor = Depends(require_scope("objects:write", write=True)), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        up = conn.execute(
            "SELECT * FROM multipart_uploads WHERE id = ? AND workspace_id = ? AND status = 'initiated'",
            (upload_id, actor.workspace_id),
        ).fetchone()
        if not up:
            raise HTTPException(status_code=404, detail="Multipart upload not found")
    provider = c.providers.get_provider(up["provider_id"], actor.workspace_id)
    await provider.abort_multipart_upload(up["object_key"], upload_id)
    with c.db.transaction() as conn:
        conn.execute("UPDATE multipart_uploads SET status = 'aborted', updated_at = ? WHERE id = ?", (utcnow_iso(), upload_id))
        conn.execute("DELETE FROM multipart_parts WHERE upload_id = ?", (upload_id,))
    return {"status": "aborted", "upload_id": upload_id}


# ── Images, Videos, Audio ───────────────────────────────────────────────


@router.get("/images")
async def list_images(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            "SELECT * FROM objects WHERE workspace_id = ? AND is_deleted = 0 AND mime_type LIKE 'image/%' ORDER BY created_at DESC LIMIT 200",
            (actor.workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/videos")
async def list_videos(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            """
            SELECT o.*, ma.width, ma.height, ma.duration_seconds, ma.codec_video, ma.hls_manifest_path, ma.processing_status
            FROM objects o
            LEFT JOIN media_assets ma ON ma.object_id = o.id
            WHERE o.workspace_id = ? AND o.is_deleted = 0 AND o.mime_type LIKE 'video/%'
            ORDER BY o.created_at DESC LIMIT 200
            """,
            (actor.workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/videos/{object_id}/process")
async def process_video(
    object_id: str,
    sync_mode: bool = Query(default=False),
    actor: Actor = Depends(require_writer),
    c: AppContainer = Depends(get_container),
):
    try:
        c.storage.get_object_record(object_id, actor.workspace_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    if sync_mode:
        _, stream = await c.storage.open_object_stream(object_id, actor.workspace_id)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
            async for chunk in stream:
                tmp.write(chunk)
            tmp_path = Path(tmp.name)
        try:
            return await c.video.generate_hls_and_record(
                object_id=object_id, workspace_id=actor.workspace_id, media_path=tmp_path
            )
        finally:
            tmp_path.unlink(missing_ok=True)
    jid = c.worker.enqueue(actor.workspace_id, "video_transcode", {"object_id": object_id})
    return {"job_id": jid, "status": "queued"}


@router.get("/audio")
async def list_audio(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            "SELECT * FROM objects WHERE workspace_id = ? AND is_deleted = 0 AND mime_type LIKE 'audio/%' ORDER BY created_at DESC LIMIT 200",
            (actor.workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]


# ── Share Links ─────────────────────────────────────────────────────────


@router.post("/shares")
async def create_share(body: ShareCreateRequest, actor: Actor = Depends(require_writer), c: AppContainer = Depends(get_container)):
    try:
        c.storage.get_object_record(body.object_id, actor.workspace_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    raw_token = secrets.token_urlsafe(24)
    token_hash = sha256_hex(raw_token)
    pw_hash = await asyncio.to_thread(hash_password, body.password) if body.password else None
    now = utcnow_iso()
    exp = (
        (datetime.now(timezone.utc) + timedelta(seconds=body.expires_in_seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        if body.expires_in_seconds
        else None
    )
    sid = str(uuid.uuid4())
    with c.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO share_links (id, workspace_id, object_id, token_hash, password_hash, max_downloads, download_count, expires_at, revoked_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?, NULL, ?)
            """,
            (sid, actor.workspace_id, body.object_id, token_hash, pw_hash, body.max_downloads, exp, now),
        )
    return {"id": sid, "object_id": body.object_id, "token": raw_token, "url": f"/s/{raw_token}", "expires_at": exp}


@router.get("/shares")
async def list_shares(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            "SELECT id, object_id, max_downloads, download_count, expires_at, revoked_at, created_at FROM share_links WHERE workspace_id = ? ORDER BY created_at DESC",
            (actor.workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]


@router.delete("/shares/{share_id}")
async def revoke_share(share_id: str, actor: Actor = Depends(require_writer), c: AppContainer = Depends(get_container)):
    with c.db.transaction() as conn:
        cur = conn.execute(
            "UPDATE share_links SET revoked_at = ? WHERE id = ? AND workspace_id = ?",
            (utcnow_iso(), share_id, actor.workspace_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Share link not found")
    return {"status": "revoked", "id": share_id}


# ── Static Sites, Deployments & Domains ─────────────────────────────────


@router.post("/sites")
async def create_site(body: SiteCreateRequest, actor: Actor = Depends(require_scope("sites:write", write=True)), c: AppContainer = Depends(get_container)):
    try:
        return c.sites.create_site(
            workspace_id=actor.workspace_id,
            project_id=body.project_id,
            slug=body.slug,
            name=body.name,
            spa_fallback=body.spa_fallback,
            not_found_page=body.not_found_page,
        )
    except DeploymentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/sites")
async def list_sites(actor: Actor = Depends(require_scope("sites:read")), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute("SELECT * FROM sites WHERE workspace_id = ? ORDER BY created_at DESC", (actor.workspace_id,)).fetchall()
    return [dict(r) for r in rows]


@router.post("/sites/{site_id}/deployments")
async def deploy_site_zip(
    site_id: str, file: UploadFile = File(...), actor: Actor = Depends(require_scope("sites:write", write=True)), c: AppContainer = Depends(get_container)
):
    try:
        data = await file.read()
        dep = await asyncio.to_thread(
            lambda: c.sites.deploy_zip(workspace_id=actor.workspace_id, site_id=site_id, zip_bytes=data, source_type="zip")
        )
        _audit(c, actor, "site.deploy", "deployment", str(dep["id"]))
        c.events.publish(actor.workspace_id, "site.deployed", "deployment", str(dep["id"]), f"Deployed v{dep['version_number']}")
        return dep
    except DeploymentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/deployments")
async def list_deployments(site_id: str | None = Query(default=None), actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        if site_id:
            rows = conn.execute(
                """
                SELECT d.* FROM deployments d JOIN sites s ON s.id = d.site_id
                WHERE s.workspace_id = ? AND d.site_id = ? ORDER BY d.version_number DESC
                """,
                (actor.workspace_id, site_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT d.* FROM deployments d JOIN sites s ON s.id = d.site_id
                WHERE s.workspace_id = ? ORDER BY d.created_at DESC LIMIT 100
                """,
                (actor.workspace_id,),
            ).fetchall()
    return [dict(r) for r in rows]


@router.post("/sites/{site_id}/rollback/{deployment_id}")
async def rollback_site(site_id: str, deployment_id: str, actor: Actor = Depends(require_scope("sites:write", write=True)), c: AppContainer = Depends(get_container)):
    try:
        dep = c.sites.rollback(workspace_id=actor.workspace_id, site_id=site_id, deployment_id=deployment_id)
        _audit(c, actor, "site.rollback", "deployment", deployment_id)
        return dep
    except DeploymentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/sites/{site_id}/domains")
async def add_domain(site_id: str, body: DomainCreateRequest, actor: Actor = Depends(require_scope("sites:write", write=True)), c: AppContainer = Depends(get_container)):
    try:
        return c.sites.add_domain(workspace_id=actor.workspace_id, site_id=site_id, hostname=body.hostname)
    except DeploymentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/domains/{domain_id}/verify")
async def verify_domain(domain_id: str, body: DomainVerifyRequest, actor: Actor = Depends(require_scope("sites:write", write=True)), c: AppContainer = Depends(get_container)):
    try:
        return c.sites.verify_domain(workspace_id=actor.workspace_id, domain_id=domain_id, supplied_token=body.token)
    except DeploymentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/domains")
async def list_domains(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute("SELECT * FROM domains WHERE workspace_id = ? ORDER BY created_at DESC", (actor.workspace_id,)).fetchall()
    return [dict(r) for r in rows]


# ── Synchronization ─────────────────────────────────────────────────────


@router.post("/sync/mappings")
async def create_sync_mapping(body: SyncMappingCreateRequest, actor: Actor = Depends(require_writer), c: AppContainer = Depends(get_container)):
    try:
        return c.sync.create_mapping(
            workspace_id=actor.workspace_id,
            bucket_id=body.bucket_id,
            local_path=Path(body.local_path),
            remote_prefix=body.remote_prefix,
            direction=body.direction,
            exclusions=body.exclusions,
            allow_arbitrary_path=(actor.role == "admin"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/sync/mappings")
async def list_sync_mappings(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute("SELECT * FROM sync_mappings WHERE workspace_id = ?", (actor.workspace_id,)).fetchall()
    return [dict(r) for r in rows]


@router.post("/sync/mappings/{mapping_id}/run")
async def run_sync_mapping(
    mapping_id: str, dry_run: bool = Query(default=False), actor: Actor = Depends(require_writer), c: AppContainer = Depends(get_container)
):
    try:
        return await c.sync.run_sync(mapping_id, actor.workspace_id, dry_run=dry_run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/sync/conflicts")
async def list_sync_conflicts(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            """
            SELECT sc.* FROM sync_conflicts sc
            JOIN sync_mappings sm ON sm.id = sc.mapping_id
            WHERE sm.workspace_id = ? AND sc.resolution IS NULL
            ORDER BY sc.created_at DESC
            """,
            (actor.workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/sync/conflicts/{conflict_id}/resolve")
async def resolve_sync_conflict(
    conflict_id: str, body: ConflictResolveRequest, actor: Actor = Depends(require_writer), c: AppContainer = Depends(get_container)
):
    try:
        return await c.sync.resolve_conflict(actor.workspace_id, conflict_id, body.resolution)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── Jobs, Usage & Backups ───────────────────────────────────────────────


@router.get("/jobs")
async def list_jobs(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            "SELECT * FROM processing_jobs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 100",
            (actor.workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/usage")
async def get_usage(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        ws = conn.execute("SELECT quota_bytes, used_bytes FROM workspaces WHERE id = ?", (actor.workspace_id,)).fetchone()
        counts = conn.execute(
            """
            SELECT
                COUNT(CASE WHEN is_deleted = 0 THEN 1 END) AS object_count,
                COALESCE(SUM(CASE WHEN is_deleted = 0 THEN size_bytes ELSE 0 END), 0) AS stored_bytes,
                COUNT(CASE WHEN expires_at IS NOT NULL AND is_deleted = 0 THEN 1 END) AS temp_count
            FROM objects WHERE workspace_id = ?
            """,
            (actor.workspace_id,),
        ).fetchone()
        jobs_q = conn.execute(
            "SELECT COUNT(*) AS cnt FROM processing_jobs WHERE workspace_id = ? AND status IN ('queued', 'running')",
            (actor.workspace_id,),
        ).fetchone()
        site_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM sites WHERE workspace_id = ?", (actor.workspace_id,)).fetchone()
    return {
        "workspace_id": actor.workspace_id,
        "quota_bytes": ws["quota_bytes"] if ws else 0,
        "used_bytes": ws["used_bytes"] if ws else 0,
        "stored_bytes": counts["stored_bytes"],
        "object_count": counts["object_count"],
        "temp_object_count": counts["temp_count"],
        "queued_jobs": jobs_q["cnt"],
        "site_count": site_cnt["cnt"],
    }


@router.post("/backups")
async def create_backup(actor: Actor = Depends(require_writer), c: AppContainer = Depends(get_container)):
    res = await c.backups.create_backup(actor.workspace_id)
    c.events.publish(actor.workspace_id, "backup.completed", "backup", str(res.get("id", "")), "Workspace backup created")
    return res


@router.get("/backups")
async def list_backups(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        if actor.role == "admin":
            rows = conn.execute(
                "SELECT * FROM backups WHERE workspace_id = ? OR workspace_id IS NULL ORDER BY created_at DESC",
                (actor.workspace_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM backups WHERE workspace_id = ? ORDER BY created_at DESC",
                (actor.workspace_id,),
            ).fetchall()
    return [dict(r) for r in rows]


@router.post("/backups/restore-verify")
async def restore_backup_verify(
    body: RestoreBackupRequest, actor: Actor = Depends(require_admin), c: AppContainer = Depends(get_container)
):
    archive_path = Path(body.archive_path).resolve()
    backups_root = c.config.backups_root.resolve()
    if backups_root not in archive_path.parents and archive_path != backups_root:
        raise HTTPException(status_code=403, detail="Backup archive must reside within configured backups_root")
    try:
        return await asyncio.to_thread(
            lambda: c.backups.restore_into_isolated_dir(archive_path, Path(body.target_dir), workspace_id=actor.workspace_id)
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/activity")
async def list_activity(actor: Actor = Depends(require_actor), c: AppContainer = Depends(get_container)):
    with c.db.read() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_events WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 100",
            (actor.workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]
