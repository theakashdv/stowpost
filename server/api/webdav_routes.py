"""Authenticated WebDAV endpoint for mounting STOWPOST buckets."""

from __future__ import annotations

from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse

from core.media.video import RangeNotSatisfiableError, parse_http_range
from core.permissions.auth import Actor
from server.api.deps import get_container, require_actor
from server.api.state import AppContainer

router = APIRouter(prefix="/dav", tags=["webdav"])


@router.api_route("/{bucket_name}", methods=["OPTIONS", "PROPFIND"], include_in_schema=False)
@router.api_route("/{bucket_name}/{object_path:path}", methods=["OPTIONS", "PROPFIND", "GET", "HEAD", "PUT", "DELETE", "MKCOL"], include_in_schema=False)
async def webdav_dispatch(
    bucket_name: str,
    request: Request,
    object_path: str = "",
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    method = request.method.upper()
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

    if method == "PROPFIND":
        with c.db.read() as conn:
            rows = conn.execute(
                "SELECT object_key, size_bytes, mime_type, etag, updated_at FROM objects WHERE bucket_id = ? AND is_deleted = 0",
                (bucket["id"],),
            ).fetchall()
        items_xml = [
            f"<D:response><D:href>/dav/{escape(bucket_name)}/</D:href><D:propstat><D:prop>"
            "<D:resourcetype><D:collection/></D:resourcetype></D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
        ]
        for r in rows:
            if clean_path and not r["object_key"].startswith(clean_path):
                continue
            items_xml.append(
                f"<D:response><D:href>/dav/{escape(bucket_name)}/{escape(r['object_key'])}</D:href>"
                "<D:propstat><D:prop>"
                f"<D:getcontentlength>{r['size_bytes']}</D:getcontentlength>"
                f"<D:getcontenttype>{escape(r['mime_type'])}</D:getcontenttype>"
                f"<D:getetag>\"{escape(r['etag'])}\"</D:getetag>"
                "</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
            )
        xml = '<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">' + "".join(items_xml) + "</D:multistatus>"
        return Response(content=xml, status_code=207, media_type="application/xml; charset=utf-8")

    if method == "MKCOL":
        return Response(status_code=201)

    if method == "PUT":
        if not clean_path:
            return Response(status_code=400)
        body = await request.body()
        await c.storage.put_object(
            workspace_id=actor.workspace_id,
            bucket_id=bucket["id"],
            object_key=clean_path,
            data=body,
            mime_type=request.headers.get("content-type"),
        )
        return Response(status_code=201)

    with c.db.read() as conn:
        obj = conn.execute(
            "SELECT id FROM objects WHERE bucket_id = ? AND object_key = ? AND is_deleted = 0",
            (bucket["id"], clean_path),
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
