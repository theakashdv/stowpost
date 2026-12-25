"""Public & authenticated delivery gateway for images, range/HLS video, shares, and static sites."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse

from core.media.images import IMAGE_PRESETS, ImageTransformRequest
from core.media.video import RangeNotSatisfiableError, parse_http_range
from core.permissions.auth import Actor, sha256_hex, verify_password
from core.storage.base import (
    ObjectNotFoundError,
    ProviderUnavailableError,
    UnsupportedProviderOperationError,
)
from server.api.deps import get_container, optional_actor
from server.api.state import ACTIVE_TRANSFERS, CACHE_HITS, CACHE_MISSES, AppContainer, etag_matches, if_range_matches

router = APIRouter(tags=["gateway"])


def safe_content_disposition_filename(name: str) -> str:
    cleaned = re.sub(r'[\r\n"\\]', "_", name.rsplit("/", 1)[-1]).strip()
    return cleaned or "download"


async def stream_object_delivery_response(
    *,
    c: AppContainer,
    record: dict[str, object],
    request: Request,
    cache_control: str,
    content_disposition: str | None = None,
) -> Response:
    """Serve GET/HEAD object delivery with ETag, If-None-Match (304), If-Range, and HTTP Range (206/416)."""
    object_id = str(record["id"])
    size = int(record["size_bytes"])
    etag = str(record["etag"] or record["sha256"] or object_id)
    mime = str(record["mime_type"])
    base_headers: dict[str, str] = {
        "Accept-Ranges": "bytes",
        "ETag": f'"{etag}"',
        "Cache-Control": cache_control,
    }
    if content_disposition:
        base_headers["Content-Disposition"] = content_disposition

    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=base_headers)

    if request.method == "HEAD":
        return Response(
            status_code=200,
            headers={**base_headers, "Content-Length": str(size), "Content-Type": mime},
        )

    range_header = request.headers.get("range")
    if range_header and if_range_matches(request.headers.get("if-range"), etag):
        try:
            br = parse_http_range(range_header, size)
        except RangeNotSatisfiableError:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        try:
            _, stream = await c.storage.open_object_stream(object_id, str(record["workspace_id"]), byte_range=(br.start, br.end_inclusive))
        except UnsupportedProviderOperationError as exc:
            raise HTTPException(status_code=501, detail=str(exc))

        async def _counted_range():
            ACTIVE_TRANSFERS.inc()
            try:
                async for chunk in stream:
                    yield chunk
            finally:
                ACTIVE_TRANSFERS.dec()

        return StreamingResponse(
            _counted_range(),
            status_code=206,
            media_type=mime,
            headers={
                **base_headers,
                "Content-Range": f"bytes {br.start}-{br.end_inclusive}/{size}",
                "Content-Length": str(br.length),
            },
        )

    try:
        _, stream = await c.storage.open_object_stream(object_id, str(record["workspace_id"]))
    except UnsupportedProviderOperationError as exc:
        raise HTTPException(status_code=501, detail=str(exc))

    async def _counted_full():
        ACTIVE_TRANSFERS.inc()
        try:
            async for chunk in stream:
                yield chunk
        finally:
            ACTIVE_TRANSFERS.dec()

    return StreamingResponse(
        _counted_full(),
        status_code=200,
        media_type=mime,
        headers={**base_headers, "Content-Length": str(size)},
    )


def _authorize_object_read(
    c: AppContainer,
    object_id: str,
    actor: Actor | None,
    sig_token: str | None,
    action: str = "read",
) -> dict[str, object]:
    record = c.storage.get_object_record(object_id)
    with c.db.read() as conn:
        bucket = conn.execute(
            "SELECT visibility, workspace_id FROM buckets WHERE id = ?", (record["bucket_id"],)
        ).fetchone()
    if not bucket:
        raise HTTPException(status_code=404, detail="Bucket not found")

    if bucket["visibility"] == "public":
        if not c.config.allow_telegram_public_serving:
            for loc in record["locations"]:
                with c.db.read() as conn:
                    prow = conn.execute("SELECT kind FROM storage_providers WHERE id = ?", (loc["provider_id"],)).fetchone()
                if prow and prow["kind"] == "telegram":
                    raise HTTPException(status_code=403, detail="Public serving from Telegram provider is disabled")
        return record

    if sig_token and c.secrets.verify_token("object", object_id, action, sig_token):
        return record
    if actor and actor.workspace_id == bucket["workspace_id"]:
        return record
    raise HTTPException(status_code=401, detail="Authentication or valid signed token required for private object")


async def _render_image_response(
    *,
    c: AppContainer,
    object_id: str,
    request: Request,
    req: ImageTransformRequest,
    token: str | None,
    actor: Actor | None,
) -> Response:
    try:
        record = _authorize_object_read(c, object_id, actor, token, "read")
    except ObjectNotFoundError:
        raise HTTPException(status_code=404, detail="Image not found")

    try:
        accept_header = request.headers.get("accept", "")
        cached = c.images.get_cached_variant(
            object_id=object_id,
            version_id=str(record["current_version_id"]),
            original_mime=str(record["mime_type"]),
            req=req,
            accept_header=accept_header,
        )
        if cached is not None:
            payload, content_type, etag = cached
            hit = True
        else:
            _, stream = await c.storage.open_object_stream(object_id)
            buf = bytearray()
            async for chunk in stream:
                buf.extend(chunk)
            payload, content_type, etag, hit = await c.images.render_variant(
                object_id=object_id,
                workspace_id=str(record["workspace_id"]),
                version_id=str(record["current_version_id"]),
                original_bytes=bytes(buf),
                original_mime=str(record["mime_type"]),
                req=req,
                accept_header=accept_header,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ProviderUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if hit:
        CACHE_HITS.inc()
    else:
        CACHE_MISSES.inc()

    headers = {
        "ETag": f'"{etag}"',
        "Cache-Control": "public, max-age=3600" if token is None else "private, max-age=300",
        "X-Cache": "HIT" if hit else "MISS",
        "X-Content-Type-Options": "nosniff",
    }
    if content_type == "image/svg+xml":
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"

    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=payload, status_code=200, media_type=content_type, headers=headers)


@router.get("/images/{object_id}")
@router.get("/i/{object_id}/original")
async def serve_image(
    object_id: str,
    request: Request,
    w: int | None = Query(default=None),
    h: int | None = Query(default=None),
    fit: str = Query(default="contain"),
    format: str = Query(default="auto"),
    q: int = Query(default=82),
    strip: bool = Query(default=True),
    token: str | None = Query(default=None),
    actor: Actor | None = Depends(optional_actor),
    c: AppContainer = Depends(get_container),
):
    effective_fmt = "original" if request.url.path.endswith("/original") else format
    req = ImageTransformRequest(width=w, height=h, fit=fit, fmt=effective_fmt, quality=q, strip_metadata=strip)
    return await _render_image_response(c=c, object_id=object_id, request=request, req=req, token=token, actor=actor)


@router.get("/i/{object_id}/preset/{preset_name}")
async def serve_image_preset(
    object_id: str,
    preset_name: str,
    request: Request,
    token: str | None = Query(default=None),
    actor: Actor | None = Depends(optional_actor),
    c: AppContainer = Depends(get_container),
):
    preset = IMAGE_PRESETS.get(preset_name.lower())
    if not preset:
        raise HTTPException(status_code=404, detail=f"Unknown preset: {preset_name}")
    req = ImageTransformRequest(
        width=int(preset["w"]),  # type: ignore[arg-type]
        height=int(preset["h"]),  # type: ignore[arg-type]
        fit=str(preset["fit"]),
        fmt=str(preset["format"]),
        quality=int(preset["q"]),  # type: ignore[arg-type]
    )
    return await _render_image_response(c=c, object_id=object_id, request=request, req=req, token=token, actor=actor)


@router.get("/i/{object_id}/w/{width}")
@router.get("/i/{object_id}/w/{width}/format/{fmt}")
async def serve_image_path_transform(
    object_id: str,
    width: int,
    request: Request,
    fmt: str = "auto",
    token: str | None = Query(default=None),
    actor: Actor | None = Depends(optional_actor),
    c: AppContainer = Depends(get_container),
):
    req = ImageTransformRequest(width=width, fmt=fmt)
    return await _render_image_response(c=c, object_id=object_id, request=request, req=req, token=token, actor=actor)


@router.head("/videos/{object_id}")
@router.get("/videos/{object_id}")
async def stream_video(
    object_id: str,
    request: Request,
    token: str | None = Query(default=None),
    actor: Actor | None = Depends(optional_actor),
    c: AppContainer = Depends(get_container),
):
    try:
        record = _authorize_object_read(c, object_id, actor, token, "read")
    except ObjectNotFoundError:
        raise HTTPException(status_code=404, detail="Video not found")

    cache_control = "public, max-age=3600" if token is None else "private, max-age=300"
    return await stream_object_delivery_response(
        c=c,
        record=record,
        request=request,
        cache_control=cache_control,
    )


@router.get("/videos/{object_id}/hls/{asset_path:path}")
async def serve_hls_asset(
    object_id: str,
    asset_path: str,
    request: Request,
    token: str | None = Query(default=None),
    actor: Actor | None = Depends(optional_actor),
    c: AppContainer = Depends(get_container),
):
    try:
        _authorize_object_read(c, object_id, actor, token, "read")
    except ObjectNotFoundError:
        raise HTTPException(status_code=404, detail="Video not found")

    hls_root = (c.video.hls_root / object_id).resolve()
    parts = [p for p in asset_path.strip("/").split("/") if p]
    if not parts or any(p in (".", "..") or "\x00" in p for p in parts):
        raise HTTPException(status_code=400, detail="Invalid HLS path")
    target = (hls_root / Path(*parts)).resolve()
    if hls_root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="HLS asset not found")

    if target.suffix == ".m3u8":
        content = target.read_text(encoding="utf-8")
        if token:
            rewritten = []
            for line in content.splitlines():
                if line and not line.startswith("#") and "?token=" not in line:
                    rewritten.append(f"{line}?token={token}")
                else:
                    rewritten.append(line)
            content = "\n".join(rewritten) + "\n"
        m3u8_etag = hashlib.sha256(content.encode("utf-8")).hexdigest()[:32]
        hls_headers = {
            "ETag": f'"{m3u8_etag}"',
            "Cache-Control": "private, no-cache" if token else "public, max-age=60",
        }
        if etag_matches(request.headers.get("if-none-match"), m3u8_etag):
            return Response(status_code=304, headers=hls_headers)
        return Response(content=content, media_type="application/vnd.apple.mpegurl", headers=hls_headers)
    return FileResponse(target, media_type="video/mp2t")


@router.get("/videos/{object_id}/poster")
async def serve_video_poster(
    object_id: str,
    token: str | None = Query(default=None),
    actor: Actor | None = Depends(optional_actor),
    c: AppContainer = Depends(get_container),
):
    try:
        _authorize_object_read(c, object_id, actor, token, "read")
    except ObjectNotFoundError:
        raise HTTPException(status_code=404, detail="Video not found")
    poster = c.video.posters_root / f"{object_id}.jpg"
    if not poster.is_file():
        raise HTTPException(status_code=404, detail="Poster not generated")
    return FileResponse(poster, media_type="image/jpeg")


@router.head("/s/{share_token}")
@router.get("/s/{share_token}")
async def resolve_share_link(
    share_token: str,
    request: Request,
    password: str | None = Query(default=None),
    c: AppContainer = Depends(get_container),
):
    from core.metadata.db import utcnow_iso

    token_hash = sha256_hex(share_token)
    now = utcnow_iso()
    with c.db.read() as conn:
        row = conn.execute("SELECT * FROM share_links WHERE token_hash = ?", (token_hash,)).fetchone()
    if not row or row["revoked_at"] is not None:
        raise HTTPException(status_code=404, detail="Share link not found or revoked")
    if row["expires_at"] and row["expires_at"] <= now:
        raise HTTPException(status_code=410, detail="Share link expired")
    if row["max_downloads"] is not None and int(row["download_count"]) >= int(row["max_downloads"]):
        raise HTTPException(status_code=410, detail="Share link download limit reached")
    if row["password_hash"]:
        if not password or not verify_password(password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="Password required for share link")

    try:
        record = c.storage.get_object_record(row["object_id"], row["workspace_id"])
    except ObjectNotFoundError:
        raise HTTPException(status_code=410, detail="Shared object no longer exists or expired")

    etag = str(record["etag"] or record["sha256"] or record["id"])
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(
            status_code=304,
            headers={"ETag": f'"{etag}"', "Accept-Ranges": "bytes", "Cache-Control": "no-store"},
        )

    if request.method != "HEAD":
        # Atomic conditional download_count increment only for GET transfers (not HEAD or 304)
        with c.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE share_links
                SET download_count = download_count + 1
                WHERE id = ? AND revoked_at IS NULL
                  AND (expires_at IS NULL OR expires_at > ?)
                  AND (max_downloads IS NULL OR download_count < max_downloads)
                """,
                (row["id"], now),
            )
            if cur.rowcount != 1:
                raise HTTPException(status_code=410, detail="Share link expired or download limit reached")

    filename = safe_content_disposition_filename(str(record["object_key"]))
    return await stream_object_delivery_response(
        c=c,
        record=record,
        request=request,
        cache_control="no-store",
        content_disposition=f'inline; filename="{filename}"',
    )


@router.get("/sites/{slug}")
@router.get("/sites/{slug}/{file_path:path}")
async def serve_static_site(
    slug: str,
    file_path: str = "",
    c: AppContainer = Depends(get_container),
):
    try:
        asset, mime, custom_headers, status_code = c.sites.resolve_site_file(slug, file_path, by_host=False)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found")
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    headers = {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        **{str(k): str(v) for k, v in custom_headers.items()},
    }
    return FileResponse(asset, status_code=status_code, media_type=mime, headers=headers)
