"""STOWPOST v2.0 (FOUNDRY) API router for DAM, Search, Workflows, Plugins, and MCP."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from core.automation.engine import SsrfBlockedError, WorkflowEngine
from core.dam.service import DamService
from core.permissions.auth import Actor
from core.search.service import SearchService
from core.storage.base import ObjectNotFoundError, ProviderUnavailableError
from plugins.loader import PluginLoader, PluginPermissionError, PluginValidationError
from server.api.deps import get_container, require_actor, require_admin, require_scope
from server.api.state import AppContainer
from server.mcp.server import dispatch as mcp_dispatch

router = APIRouter(prefix="/v1", tags=["v2-platform"])


def _dam(c: AppContainer) -> DamService:
    svc = getattr(c, "dam", None)
    if svc is None:
        svc = DamService(c.db, c.storage, c.config)
        setattr(c, "dam", svc)
    return svc


def _search(c: AppContainer) -> SearchService:
    svc = getattr(c, "search", None)
    if svc is None:
        svc = SearchService(c.db)
        setattr(c, "search", svc)
    return svc


def _workflows(c: AppContainer) -> WorkflowEngine:
    svc = getattr(c, "workflows", None)
    if svc is None:
        svc = WorkflowEngine(c.config, c.db, c.storage, c.images)
        setattr(c, "workflows", svc)
    return svc


def _plugins(c: AppContainer) -> PluginLoader:
    svc = getattr(c, "plugins", None)
    if svc is None:
        svc = PluginLoader(c.db)
        setattr(c, "plugins", svc)
    return svc


# ── Request Models ───────────────────────────────────────────────────────


class CollectionCreateRequest(BaseModel):
    name: str
    description: str = ""
    color_label: str = "cobalt"
    is_smart: bool = False
    smart_query: str | None = None


class CollectionItemRequest(BaseModel):
    object_id: str


class CollectionShareRequest(BaseModel):
    expires_in_seconds: int | None = 86400


class TagCreateRequest(BaseModel):
    object_id: str
    tag: str
    color: str = "slate"


class ObjectTagBody(BaseModel):
    tag: str
    color: str = "slate"


class SavedSearchCreateRequest(BaseModel):
    name: str
    query: str


class BatchActionRequest(BaseModel):
    action: str  # move | tag | delete | export_zip
    object_ids: list[str] = Field(min_length=1, max_length=200)
    target_bucket_id: str | None = None
    tag: str | None = None
    color: str = "slate"


class WorkflowCreateRequest(BaseModel):
    yaml_spec: str | None = None
    spec: dict[str, Any] | None = None
    name: str | None = None
    on: dict[str, Any] | None = None
    event_type: str | None = None
    bucket_filter: str | None = None
    conditions: dict[str, Any] = Field(default_factory=dict)
    actions: list[dict[str, Any]] | None = None
    is_enabled: bool = True


class WorkflowRunRequest(BaseModel):
    event: dict[str, Any] = Field(default_factory=dict)
    dry_run: bool = False


class PluginRegisterRequest(BaseModel):
    manifest: dict[str, Any] | None = None
    name: str | None = None
    version: str = "1.0.0"
    category: str = "processor"
    plugin_name: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    is_enabled: bool = True


class PluginExecuteRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)
    granted_permissions: list[str] | None = None


# ── DAM: Collections ─────────────────────────────────────────────────────


@router.post("/collections")
async def create_collection(
    body: CollectionCreateRequest,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).create_collection(
            actor.workspace_id,
            body.name,
            description=body.description,
            color_label=body.color_label,
            is_smart=body.is_smart,
            smart_query=body.smart_query,
        )
    except ValueError as exc:
        status = 409 if "already exists" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc))


@router.get("/collections")
async def list_collections(
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    return _dam(c).list_collections(actor.workspace_id)


@router.get("/collections/shared/{share_token}")
async def get_shared_collection(
    share_token: str,
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).resolve_shared_collection(share_token)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=410, detail=str(exc))


@router.get("/collections/{collection_id}")
async def get_collection(
    collection_id: str,
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).get_collection(actor.workspace_id, collection_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/collections/{collection_id}/items")
async def list_collection_items(
    collection_id: str,
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).get_collection(actor.workspace_id, collection_id).get("items", [])
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/collections/{collection_id}/items")
async def add_collection_item(
    collection_id: str,
    body: CollectionItemRequest,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).add_item(actor.workspace_id, collection_id, body.object_id)
    except (LookupError, ObjectNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/collections/{collection_id}/items/{object_id}")
async def remove_collection_item(
    collection_id: str,
    object_id: str,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).remove_item(actor.workspace_id, collection_id, object_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/collections/{collection_id}/share")
async def share_collection(
    collection_id: str,
    body: CollectionShareRequest,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).share_collection(
            actor.workspace_id,
            collection_id,
            expires_in_seconds=body.expires_in_seconds,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── DAM: Object Tags ─────────────────────────────────────────────────────


@router.post("/tags")
async def add_object_tag(
    body: TagCreateRequest,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).add_tag(actor.workspace_id, body.object_id, body.tag, color=body.color)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/tags")
async def list_object_tags(
    object_id: str | None = Query(default=None),
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).list_tags(actor.workspace_id, object_id=object_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/tags")
async def remove_object_tag_query(
    object_id: str = Query(...),
    tag: str = Query(...),
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).remove_tag(actor.workspace_id, object_id, tag)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/tags/{object_id}/{tag}")
async def remove_object_tag_path(
    object_id: str,
    tag: str,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).remove_tag(actor.workspace_id, object_id, tag)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/objects/{object_id}/tags")
async def get_object_tags_alias(
    object_id: str,
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).list_tags(actor.workspace_id, object_id=object_id)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/objects/{object_id}/tags")
async def add_object_tag_alias(
    object_id: str,
    body: ObjectTagBody,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).add_tag(actor.workspace_id, object_id, body.tag, color=body.color)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/objects/{object_id}/tags/{tag}")
async def delete_object_tag_alias(
    object_id: str,
    tag: str,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).remove_tag(actor.workspace_id, object_id, tag)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── DAM: Saved Searches & Duplicates & Batch ─────────────────────────────


@router.post("/saved-searches")
async def create_saved_search(
    body: SavedSearchCreateRequest,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).create_saved_search(actor.workspace_id, body.name, body.query)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/saved-searches")
async def list_saved_searches(
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    return _dam(c).list_saved_searches(actor.workspace_id)


@router.delete("/saved-searches/{search_id}")
async def delete_saved_search(
    search_id: str,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _dam(c).delete_saved_search(actor.workspace_id, search_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/duplicates")
async def find_duplicates(
    limit: int = Query(default=100, ge=1, le=200),
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    return _dam(c).find_duplicates(actor.workspace_id, limit=limit)


@router.post("/batch")
async def run_batch_action(
    body: BatchActionRequest,
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    if body.action.strip().lower() != "export_zip":
        if actor.role == "viewer":
            raise HTTPException(status_code=403, detail="Write permission denied for viewer role")
        if not actor.has_scope("objects:write"):
            raise HTTPException(status_code=403, detail="Missing required scope: objects:write")
    try:
        res = await _dam(c).batch_action(
            actor.workspace_id,
            body.action,
            body.object_ids,
            target_bucket_id=body.target_bucket_id,
            tag=body.tag,
            color=body.color,
        )
    except (LookupError, ObjectNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if body.action.strip().lower() == "export_zip":
        zip_path = Path(str(res["zip_path"]))
        return FileResponse(
            zip_path,
            media_type="application/zip",
            filename="stowpost-export.zip",
            background=BackgroundTask(lambda p=zip_path: p.unlink(missing_ok=True)),
        )
    return res


# ── Operator & FTS5 Search ───────────────────────────────────────────────


@router.get("/search")
async def search_objects(
    q: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        return _search(c).search(actor.workspace_id, q, limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── Automation Workflows ─────────────────────────────────────────────────


@router.post("/workflows")
async def create_workflow(
    body: WorkflowCreateRequest,
    actor: Actor = Depends(require_scope("workflows:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    spec: str | dict[str, Any]
    if body.yaml_spec is not None:
        spec = body.yaml_spec
    elif body.spec is not None:
        spec = body.spec
    else:
        spec = {
            "name": body.name,
            "on": body.on,
            "event_type": body.event_type,
            "bucket_filter": body.bucket_filter,
            "conditions": body.conditions,
            "actions": body.actions,
        }
    try:
        return _workflows(c).create_workflow(actor.workspace_id, spec, is_enabled=body.is_enabled)
    except SsrfBlockedError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        status = 409 if "already exists" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc))


@router.get("/workflows")
async def list_workflows(
    actor: Actor = Depends(require_scope("workflows:read")),
    c: AppContainer = Depends(get_container),
):
    return _workflows(c).list_workflows(actor.workspace_id)


@router.get("/workflows/runs")
async def list_all_workflow_runs(
    limit: int = Query(default=100, ge=1, le=200),
    actor: Actor = Depends(require_scope("workflows:read")),
    c: AppContainer = Depends(get_container),
):
    return _workflows(c).list_runs(actor.workspace_id, workflow_id=None, limit=limit)


@router.get("/workflows/{workflow_id}")
async def get_workflow(
    workflow_id: str,
    actor: Actor = Depends(require_scope("workflows:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        return _workflows(c).get_workflow(actor.workspace_id, workflow_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/workflows/{workflow_id}")
async def delete_workflow(
    workflow_id: str,
    actor: Actor = Depends(require_scope("workflows:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _workflows(c).delete_workflow(actor.workspace_id, workflow_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/workflows/{workflow_id}/runs")
async def list_workflow_runs(
    workflow_id: str,
    limit: int = Query(default=100, ge=1, le=200),
    actor: Actor = Depends(require_scope("workflows:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        _workflows(c).get_workflow(actor.workspace_id, workflow_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return _workflows(c).list_runs(actor.workspace_id, workflow_id=workflow_id, limit=limit)


@router.post("/workflows/{workflow_id}/run")
async def run_workflow(
    workflow_id: str,
    body: WorkflowRunRequest,
    actor: Actor = Depends(require_scope("workflows:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return await _workflows(c).run_workflow(
            actor.workspace_id,
            workflow_id,
            body.event,
            dry_run=body.dry_run,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SsrfBlockedError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/workflows/{workflow_id}/test")
async def test_workflow_alias(
    workflow_id: str,
    body: WorkflowRunRequest = WorkflowRunRequest(dry_run=True),
    actor: Actor = Depends(require_scope("workflows:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    return await run_workflow(
        workflow_id,
        WorkflowRunRequest(event=body.event, dry_run=True),
        actor=actor,
        c=c,
    )


# ── Open-Source Plugins ──────────────────────────────────────────────────


@router.post("/plugins")
async def register_plugin(
    body: PluginRegisterRequest,
    actor: Actor = Depends(require_admin),
    c: AppContainer = Depends(get_container),
):
    if not actor.has_scope("plugins:write"):
        raise HTTPException(status_code=403, detail="Missing required scope: plugins:write")
    loader = _plugins(c)
    try:
        if body.manifest is not None:
            manifest = dict(body.manifest)
            if body.name and "name" not in manifest:
                manifest["name"] = body.name
            if body.version and "version" not in manifest:
                manifest["version"] = body.version
            if body.category and "category" not in manifest:
                manifest["category"] = body.category
            if "permissions" not in manifest:
                manifest["permissions"] = ["audit:write"]
            return loader.register_plugin(
                actor.workspace_id,
                manifest,
                body.config,
                is_enabled=body.is_enabled,
            )
        if body.plugin_name:
            resolved_dir = loader._resolve_plugin_dir(body.plugin_name.strip())
            return loader.register_from_dir(actor.workspace_id, resolved_dir, body.config)
        raise ValueError("Either manifest or plugin_name is required")
    except PluginValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/plugins")
async def list_plugins(
    actor: Actor = Depends(require_scope("plugins:read")),
    c: AppContainer = Depends(get_container),
):
    return _plugins(c).list_plugins(actor.workspace_id)


@router.get("/plugins/{plugin_id}")
async def get_plugin(
    plugin_id: str,
    actor: Actor = Depends(require_scope("plugins:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        return _plugins(c).get_plugin(actor.workspace_id, plugin_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/plugins/{plugin_id}/enable")
async def enable_plugin(
    plugin_id: str,
    actor: Actor = Depends(require_admin),
    c: AppContainer = Depends(get_container),
):
    if not actor.has_scope("plugins:write"):
        raise HTTPException(status_code=403, detail="Missing required scope: plugins:write")
    try:
        return _plugins(c).enable_plugin(actor.workspace_id, plugin_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/plugins/{plugin_id}/disable")
async def disable_plugin(
    plugin_id: str,
    actor: Actor = Depends(require_admin),
    c: AppContainer = Depends(get_container),
):
    if not actor.has_scope("plugins:write"):
        raise HTTPException(status_code=403, detail="Missing required scope: plugins:write")
    try:
        return _plugins(c).disable_plugin(actor.workspace_id, plugin_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/plugins/{plugin_id}/health")
@router.post("/plugins/{plugin_id}/test")
async def check_plugin_health(
    plugin_id: str,
    actor: Actor = Depends(require_scope("plugins:write", write=True)),
    c: AppContainer = Depends(get_container),
):
    try:
        return _plugins(c).check_health(actor.workspace_id, plugin_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/plugins/{plugin_id}/execute")
async def execute_plugin(
    plugin_id: str,
    body: PluginExecuteRequest,
    actor: Actor = Depends(require_admin),
    c: AppContainer = Depends(get_container),
):
    if not actor.has_scope("plugins:write"):
        raise HTTPException(status_code=403, detail="Missing required scope: plugins:write")
    effective_grant = body.granted_permissions
    if "*" not in actor.scopes:
        if effective_grant is not None:
            effective_grant = [p for p in effective_grant if actor.has_scope(p)]
        else:
            effective_grant = list(actor.scopes)
    try:
        return await _plugins(c).run_plugin(
            actor.workspace_id,
            plugin_id,
            body.payload,
            granted_permissions=effective_grant,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PluginPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except (PluginValidationError, SsrfBlockedError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── MCP JSON-RPC 2.0 HTTP Endpoint ───────────────────────────────────────


@router.post("/mcp")
async def mcp_jsonrpc_endpoint(
    request_dict: dict[str, Any],
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    resp = await mcp_dispatch(request_dict, c, actor)
    if resp is None:
        return Response(status_code=204)
    return resp
