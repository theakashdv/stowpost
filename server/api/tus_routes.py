"""TUS v1.0.0 resumable upload HTTP endpoints (/v1/tus)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from core.permissions.auth import Actor
from core.storage.base import ObjectNotFoundError, VersionConflictError
from core.transfers.tus import TusError, TusOffsetConflictError, parse_tus_metadata
from server.api.deps import get_container, require_scope
from server.api.state import AppContainer

router = APIRouter(prefix="/v1", tags=["tus-uploads"])

TUS_VERSION = "1.0.0"
TUS_EXTENSIONS = "creation,termination"


def _tus_headers(c: AppContainer, extra: dict[str, str] | None = None) -> dict[str, str]:
    base = {
        "Tus-Resumable": TUS_VERSION,
        "Tus-Version": TUS_VERSION,
        "Tus-Extension": TUS_EXTENSIONS,
        "Tus-Max-Size": str(c.config.max_upload_bytes),
        "Cache-Control": "no-store",
    }
    if extra:
        base.update(extra)
    return base


def _require_tus_header(request: Request) -> None:
    ver = request.headers.get("tus-resumable")
    if ver is not None and ver.strip() != TUS_VERSION:
        raise HTTPException(
            status_code=412,
            detail=f"Unsupported Tus-Resumable version {ver!r}; expected {TUS_VERSION}",
            headers={"Tus-Version": TUS_VERSION},
        )


@router.options("/tus")
@router.options("/tus/{upload_id}")
async def tus_options(c: AppContainer = Depends(get_container)) -> Response:
    return Response(status_code=204, headers=_tus_headers(c))


@router.post("/tus")
async def tus_create_upload(
    request: Request,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
) -> Response:
    _require_tus_header(request)
    raw_len = request.headers.get("upload-length")
    if raw_len is None:
        raise HTTPException(status_code=400, detail="Upload-Length header is required")
    try:
        upload_length = int(raw_len.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="Upload-Length must be an integer")

    try:
        meta = parse_tus_metadata(request.headers.get("upload-metadata"))
    except TusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))

    bucket_id = meta.get("bucket_id") or request.headers.get("x-stowpost-bucket-id") or request.query_params.get("bucket_id")
    if not bucket_id:
        raise HTTPException(status_code=400, detail="bucket_id is required in Upload-Metadata, X-Stowpost-Bucket-Id, or query")

    object_key = (
        meta.get("object_key")
        or meta.get("filename")
        or request.headers.get("x-stowpost-object-key")
        or f"tus-upload-{upload_length}"
    )
    mime_type = meta.get("mime_type") or meta.get("filetype") or request.headers.get("x-stowpost-mime-type") or "application/octet-stream"
    storage_class = meta.get("storage_class") or None
    provider_id = meta.get("provider_id") or None
    expected_version_id = meta.get("expected_version_id") or request.headers.get("x-stowpost-expected-version-id")

    try:
        info = c.tus.create_upload(
            actor=actor,
            bucket_id=bucket_id.strip(),
            object_key=object_key,
            upload_length=upload_length,
            mime_type=mime_type,
            storage_class=storage_class,
            provider_id=provider_id,
            expected_version_id=expected_version_id,
            upload_metadata=meta,
        )
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except VersionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except TusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    upload_id = str(info["id"])
    headers = _tus_headers(
        c,
        {
            "Location": f"/v1/tus/{upload_id}",
            "Upload-Offset": str(info["upload_offset"]),
            "Upload-Expires": str(info["expires_at"]),
            "X-Stowpost-Upload-Id": upload_id,
        },
    )
    if upload_length == 0:
        finalized = await c.tus.finalize_upload(upload_id, actor)
        if finalized.get("finalized_object_id"):
            headers["X-Stowpost-Object-Id"] = str(finalized["finalized_object_id"])
    return Response(status_code=201, headers=headers)


@router.head("/tus/{upload_id}")
async def tus_head_upload(
    upload_id: str,
    request: Request,
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
) -> Response:
    _require_tus_header(request)
    try:
        info = c.tus.get_upload(upload_id, actor)
    except TusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))

    extra = {
        "Upload-Offset": str(info["upload_offset"]),
        "Upload-Length": str(info["upload_length"]),
        "Upload-Expires": str(info["expires_at"]),
        "X-Stowpost-Upload-Status": str(info["status"]),
    }
    if info.get("finalized_object_id"):
        extra["X-Stowpost-Object-Id"] = str(info["finalized_object_id"])
    return Response(status_code=200, headers=_tus_headers(c, extra))


@router.get("/tus/{upload_id}")
async def tus_get_upload_json(
    upload_id: str,
    actor: Actor = Depends(require_scope("objects:read")),
    c: AppContainer = Depends(get_container),
):
    try:
        return c.tus.get_upload(upload_id, actor)
    except TusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.patch("/tus/{upload_id}")
async def tus_patch_upload(
    upload_id: str,
    request: Request,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
) -> Response:
    _require_tus_header(request)
    ct = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ct != "application/offset+octet-stream":
        raise HTTPException(status_code=415, detail="PATCH requires Content-Type: application/offset+octet-stream")

    raw_off = request.headers.get("upload-offset")
    if raw_off is None:
        raise HTTPException(status_code=400, detail="Upload-Offset header is required")
    try:
        expected_offset = int(raw_off.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="Upload-Offset must be an integer")

    try:
        info = await c.tus.append_chunk(
            upload_id=upload_id,
            actor=actor,
            expected_offset=expected_offset,
            chunk_stream=request.stream(),
        )
    except TusOffsetConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=str(exc),
            headers=_tus_headers(c, {"Upload-Offset": str(exc.actual_offset)}),
        )
    except VersionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except TusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    extra = {
        "Upload-Offset": str(info["upload_offset"]),
        "Upload-Expires": str(info["expires_at"]),
        "X-Stowpost-Upload-Status": str(info["status"]),
    }
    if info.get("finalized_object_id"):
        extra["X-Stowpost-Object-Id"] = str(info["finalized_object_id"])
        c.events.publish(
            actor.workspace_id,
            "tus.completed",
            "object",
            str(info["finalized_object_id"]),
            f"Completed resumable upload {info['object_key']}",
        )
    else:
        c.events.publish(
            actor.workspace_id,
            "tus.progress",
            "tus",
            upload_id,
            f"Uploaded {info['upload_offset']}/{info['upload_length']} B",
            {"upload_offset": info["upload_offset"], "upload_length": info["upload_length"]},
        )
    return Response(status_code=204, headers=_tus_headers(c, extra))


@router.delete("/tus/{upload_id}")
async def tus_delete_upload(
    upload_id: str,
    request: Request,
    actor: Actor = Depends(require_scope("objects:write", write=True)),
    c: AppContainer = Depends(get_container),
) -> Response:
    _require_tus_header(request)
    try:
        c.tus.abort_upload(upload_id, actor)
    except TusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    return Response(status_code=204, headers=_tus_headers(c))
