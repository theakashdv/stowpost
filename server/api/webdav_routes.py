"""Authenticated WebDAV endpoint for mounting STOWPOST buckets."""

from __future__ import annotations

import tempfile
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from core.media.video import RangeNotSatisfiableError, parse_http_range
from core.metadata.db import utcnow_iso
from core.permissions.auth import Actor
from server.api.deps import get_container, require_actor
from server.api.state import AppContainer

router = APIRouter(prefix="/dav", tags=["webdav"])


@router.api_route("/{bucket_name}", methods=["OPTIONS", "PROPFIND"], include_in_schema=False)
@router.api_route(
    "/{bucket_name}/{object_path:path}",
    methods=["OPTIONS", "PROPFIND", "GET", "HEAD", "PUT", "DELETE", "MKCOL"],
    include_in_schema=False,
)
async def webdav_dispatch(
    bucket_name: str,
    request: Request,
    object_path: str = "",
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    method = request.method.upper()
    if method in ("PUT", "DELETE", "MKCOL") and actor.role == "viewer":
        raise HTTPException(status_code=403, detail="Write permission denied for viewer role")
    if method == "OPTIONS":
        return Response(
            status_code=200,
            headers={"DAV": "1", "Allow": "OPTIONS, PROPFIND, GET, HEAD, PUT, DELETE, MKCOL"},
        )

    with c.db.read() as conn:
        bucket = conn.execute(
            "SELECT id, name FROM buckets WHERE workspace_id = ? AND name = ?",
            (actor.workspace_id, bucket_name),
        ).fetchone()
    if not bucket:
        return Response(status_code=404)

    clean_path = object_path.strip("/")
    now = utcnow_iso()

    if method == "PROPFIND":
        with c.db.read() as conn:
            rows = conn.execute(
                """
                SELECT object_key, size_bytes, mime_type, etag, updated_at FROM objects
                WHERE bucket_id = ? AND is_deleted = 0 AND (expires_at IS NULL OR expires_at > ?)
                """,
                (bucket["id"], now),
            ).fetchall()
        items_xml = [
            f"<D:response><D:href>/dav/{escape(bucket_name)}/</D:href><D:propstat><D:prop>"
            "<D:resourcetype><D:collection/></D:resourcetype></D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
        ]
        for r in rows:
            key = r["object_key"]
            if clean_path and key != clean_path and not key.startswith(clean_path + "/"):
                continue
            items_xml.append(
                f"<D:response><D:href>/dav/{escape(bucket_name)}/{escape(key)}</D:href>"
                "<D:propstat><D:prop>"
                f"<D:getcontentlength>{r['size_bytes']}</D:getcontentlength>"
                f"<D:getcontenttype>{escape(r['mime_type'])}</D:getcontenttype>"
                f"<D:getetag>\"{escape(r['etag'])}\"</D:getetag>"
                "</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
            )
        xml = '<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">' + "".join(items_xml) + "</D:multistatus>"
        return Response(content=xml, status_code=207, media_type="application/xml; charset=utf-8")

    if method == "MKCOL":
        if not clean_path:
            return Response(status_code=405)
        # Persist virtual folder marker object so directory hierarchy survives PROPFIND
        await c.storage.put_object(
            workspace_id=actor.workspace_id,
            bucket_id=bucket["id"],
            object_key=f"{clean_path}/.keep",
            data=b"",
            mime_type="application/x-directory",
        )
        return Response(status_code=201)

    if method == "PUT":
        if not clean_path:
            return Response(status_code=400)
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stage:
            total = 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > c.config.max_upload_bytes:
                    return Response(status_code=413)
                stage.write(chunk)
            stage.seek(0)
            await c.storage.put_object(
                workspace_id=actor.workspace_id,
                bucket_id=bucket["id"],
                object_key=clean_path,
                data=stage,
                mime_type=request.headers.get("content-type"),
            )
        return Response(status_code=201)

    with c.db.read() as conn:
        obj = conn.execute(
            "SELECT id FROM objects WHERE bucket_id = ? AND object_key = ? AND is_deleted = 0 AND (expires_at IS NULL OR expires_at > ?)",
            (bucket["id"], clean_path, now),
        ).fetchone()
    if not obj:
        return Response(status_code=404)

    if method == "DELETE":
        c.storage.soft_delete_object(actor.workspace_id, obj["id"])
        return Response(status_code=204)

    record = c.storage.get_object_record(obj["id"], actor.workspace_id)
    size = int(record["size_bytes"])
    if method == "HEAD":
        return Response(
            status_code=200,
            headers={
                "Content-Length": str(size),
                "Content-Type": str(record["mime_type"]),
                "Accept-Ranges": "bytes",
                "ETag": f'"{record["etag"]}"',
            },
        )

    range_header = request.headers.get("range")
    if range_header:
        try:
            br = parse_http_range(range_header, size)
        except RangeNotSatisfiableError:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        _, stream = await c.storage.open_object_stream(obj["id"], actor.workspace_id, (br.start, br.end_inclusive))
        return StreamingResponse(
            stream,
            status_code=206,
            media_type=str(record["mime_type"]),
            headers={
                "Accept-Ranges": "bytes",
                "Content-Range": f"bytes {br.start}-{br.end_inclusive}/{size}",
                "Content-Length": str(br.length),
            },
        )
    _, stream = await c.storage.open_object_stream(obj["id"], actor.workspace_id)
    return StreamingResponse(stream, status_code=200, media_type=str(record["mime_type"]))
