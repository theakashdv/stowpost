"""Explicitly documented S3-compatible REST API subset under /s3."""

from __future__ import annotations

import uuid
from urllib.parse import unquote
from xml.sax.saxutils import escape

import defusedxml.ElementTree as ET
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from core.media.video import RangeNotSatisfiableError, parse_http_range
from core.permissions.auth import Actor
from core.storage.base import ObjectNotFoundError
from server.api.deps import get_container, require_actor
from server.api.state import AppContainer

router = APIRouter(prefix="/s3", tags=["s3-compatible"])


def _xml_response(xml_body: str, status_code: int = 200) -> Response:
    return Response(content=xml_body, status_code=status_code, media_type="application/xml")


def _s3_error(code: str, message: str, status_code: int) -> Response:
    body = f'<?xml version="1.0" encoding="UTF-8"?><Error><Code>{escape(code)}</Code><Message>{escape(message)}</Message></Error>'
    return _xml_response(body, status_code=status_code)


@router.get("/{bucket_name}")
async def s3_list_objects_v2(
    bucket_name: str,
    request: Request,
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    prefix = request.query_params.get("prefix", "")
    max_keys = min(1000, max(1, int(request.query_params.get("max-keys", "1000"))))
    with c.db.read() as conn:
        bucket = conn.execute(
            "SELECT id FROM buckets WHERE workspace_id = ? AND name = ?",
            (actor.workspace_id, bucket_name),
        ).fetchone()
        if not bucket:
            return _s3_error("NoSuchBucket", f"Bucket '{bucket_name}' does not exist", 404)
        rows = conn.execute(
            """
            SELECT object_key, size_bytes, etag, updated_at FROM objects
            WHERE bucket_id = ? AND is_deleted = 0 AND object_key LIKE ?
            ORDER BY object_key ASC LIMIT ?
            """,
            (bucket["id"], f"{prefix}%", max_keys),
        ).fetchall()

    contents_xml = "".join(
        f"<Contents><Key>{escape(r['object_key'])}</Key><LastModified>{escape(r['updated_at'])}</LastModified>"
        f"<ETag>\"{escape(r['etag'])}\"</ETag><Size>{r['size_bytes']}</Size><StorageClass>STANDARD</StorageClass></Contents>"
        for r in rows
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        f"<Name>{escape(bucket_name)}</Name><Prefix>{escape(prefix)}</Prefix>"
        f"<KeyCount>{len(rows)}</KeyCount><MaxKeys>{max_keys}</MaxKeys><IsTruncated>false</IsTruncated>"
        f"{contents_xml}</ListBucketResult>"
    )
    return _xml_response(xml)


@router.put("/{bucket_name}")
async def s3_create_bucket(
    bucket_name: str,
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        proj = conn.execute(
            "SELECT id FROM projects WHERE workspace_id = ? ORDER BY created_at ASC LIMIT 1",
            (actor.workspace_id,),
        ).fetchone()
    if not proj:
        proj = c.storage.create_project(actor.workspace_id, "Default Project", f"default-{uuid.uuid4().hex[:6]}")
        project_id = str(proj["id"])
    else:
        project_id = proj["id"]
    try:
        c.storage.create_bucket(workspace_id=actor.workspace_id, project_id=project_id, name=bucket_name)
    except Exception as exc:
        return _s3_error("BucketAlreadyExists", str(exc), 409)
    return Response(status_code=200)


@router.post("/{bucket_name}/{object_key:path}")
async def s3_multipart_control(
    bucket_name: str,
    object_key: str,
    request: Request,
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        bucket = conn.execute(
            "SELECT id, default_provider_id FROM buckets WHERE workspace_id = ? AND name = ?",
            (actor.workspace_id, bucket_name),
        ).fetchone()
        if not bucket:
            return _s3_error("NoSuchBucket", "Bucket not found", 404)

    if "uploads" in request.query_params:
        provider = c.providers.get_provider(bucket["default_provider_id"], actor.workspace_id)
        up_id = await provider.initiate_multipart_upload(object_key)
        with c.db.transaction() as conn:
            from datetime import datetime, timedelta, timezone
            from core.metadata.db import utcnow_iso

            now = utcnow_iso()
            exp = (datetime.now(timezone.utc) + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            conn.execute(
                """
                INSERT INTO multipart_uploads (id, workspace_id, bucket_id, provider_id, object_key, mime_type, storage_class, provider_upload_id, status, expires_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'application/octet-stream', 'WARM', ?, 'initiated', ?, ?, ?)
                """,
                (up_id, actor.workspace_id, bucket["id"], bucket["default_provider_id"], object_key, up_id, exp, now, now),
            )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<InitiateMultipartUploadResult>"
            f"<Bucket>{escape(bucket_name)}</Bucket><Key>{escape(object_key)}</Key><UploadId>{escape(up_id)}</UploadId>"
            "</InitiateMultipartUploadResult>"
        )
        return _xml_response(xml)

    upload_id = request.query_params.get("uploadId")
    if upload_id:
        body = await request.body()
        root = ET.fromstring(body.decode("utf-8"))
        parts: list[tuple[int, str]] = []
        for part_el in root.findall("Part"):
            num = int(part_el.findtext("PartNumber") or "0")
            etag = (part_el.findtext("ETag") or "").strip('"')
            parts.append((num, etag))
        provider = c.providers.get_provider(bucket["default_provider_id"], actor.workspace_id)
        combined = await provider.complete_multipart_upload(object_key, upload_id, parts)
        stream = await provider.get_object(object_key)
        raw = bytearray()
        async for chunk in stream:
            raw.extend(chunk)
        await provider.delete_object(object_key)
        record = await c.storage.put_object(
            workspace_id=actor.workspace_id, bucket_id=bucket["id"], object_key=object_key, data=bytes(raw)
        )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<CompleteMultipartUploadResult>"
            f"<Bucket>{escape(bucket_name)}</Bucket><Key>{escape(object_key)}</Key><ETag>\"{escape(str(record['etag']))}\"</ETag>"
            "</CompleteMultipartUploadResult>"
        )
        return _xml_response(xml)

    raise HTTPException(status_code=400, detail="Unsupported S3 POST operation")


@router.put("/{bucket_name}/{object_key:path}")
async def s3_put_or_copy_object(
    bucket_name: str,
    object_key: str,
    request: Request,
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        bucket = conn.execute(
            "SELECT id, default_provider_id FROM buckets WHERE workspace_id = ? AND name = ?",
            (actor.workspace_id, bucket_name),
        ).fetchone()
    if not bucket:
        return _s3_error("NoSuchBucket", "Bucket not found", 404)

    upload_id = request.query_params.get("uploadId")
    part_num = request.query_params.get("partNumber")
    if upload_id and part_num:
        body = await request.body()
        provider = c.providers.get_provider(bucket["default_provider_id"], actor.workspace_id)
        meta = await provider.upload_part(object_key, upload_id, int(part_num), body)
        return Response(status_code=200, headers={"ETag": f'"{meta.etag}"'})

    copy_source = request.headers.get("x-amz-copy-source")
    if copy_source:
        src_clean = unquote(copy_source).lstrip("/")
        src_bucket, _, src_key = src_clean.partition("/")
        with c.db.read() as conn:
            src_row = conn.execute(
                """
                SELECT o.id FROM objects o
                JOIN buckets b ON b.id = o.bucket_id
                WHERE b.workspace_id = ? AND b.name = ? AND o.object_key = ? AND o.is_deleted = 0
                """,
                (actor.workspace_id, src_bucket, src_key),
            ).fetchone()
        if not src_row:
            return _s3_error("NoSuchKey", "Copy source not found", 404)
        _, stream = await c.storage.open_object_stream(src_row["id"], actor.workspace_id)
        buf = bytearray()
        async for chunk in stream:
            buf.extend(chunk)
        record = await c.storage.put_object(
            workspace_id=actor.workspace_id, bucket_id=bucket["id"], object_key=object_key, data=bytes(buf)
        )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f"<CopyObjectResult><LastModified>{escape(str(record['updated_at']))}</LastModified>"
            f"<ETag>\"{escape(str(record['etag']))}\"</ETag></CopyObjectResult>"
        )
        return _xml_response(xml)

    body = await request.body()
    content_type = request.headers.get("content-type")
    record = await c.storage.put_object(
        workspace_id=actor.workspace_id,
        bucket_id=bucket["id"],
        object_key=object_key,
        data=body,
        mime_type=content_type,
    )
    return Response(status_code=200, headers={"ETag": f'"{record["etag"]}"'})


@router.head("/{bucket_name}/{object_key:path}")
@router.get("/{bucket_name}/{object_key:path}")
async def s3_get_or_head_object(
    bucket_name: str,
    object_key: str,
    request: Request,
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        row = conn.execute(
            """
            SELECT o.id FROM objects o
            JOIN buckets b ON b.id = o.bucket_id
            WHERE b.workspace_id = ? AND b.name = ? AND o.object_key = ? AND o.is_deleted = 0
            """,
            (actor.workspace_id, bucket_name, object_key),
        ).fetchone()
    if not row:
        return _s3_error("NoSuchKey", "Key does not exist", 404)

    record = c.storage.get_object_record(row["id"], actor.workspace_id)
    size = int(record["size_bytes"])
    base_headers = {
        "ETag": f'"{record["etag"]}"',
        "Accept-Ranges": "bytes",
        "Content-Length": str(size),
        "Content-Type": str(record["mime_type"]),
    }
    if request.method == "HEAD":
        return Response(status_code=200, headers=base_headers)

    range_header = request.headers.get("range")
    if range_header:
        try:
            br = parse_http_range(range_header, size)
        except RangeNotSatisfiableError:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        _, stream = await c.storage.open_object_stream(row["id"], actor.workspace_id, (br.start, br.end_inclusive))
        return StreamingResponse(
            stream,
            status_code=206,
            media_type=str(record["mime_type"]),
            headers={
                "Accept-Ranges": "bytes",
                "ETag": f'"{record["etag"]}"',
                "Content-Range": f"bytes {br.start}-{br.end_inclusive}/{size}",
                "Content-Length": str(br.length),
            },
        )

    _, stream = await c.storage.open_object_stream(row["id"], actor.workspace_id)
    return StreamingResponse(stream, status_code=200, media_type=str(record["mime_type"]), headers=base_headers)


@router.delete("/{bucket_name}/{object_key:path}")
async def s3_delete_object(
    bucket_name: str,
    object_key: str,
    actor: Actor = Depends(require_actor),
    c: AppContainer = Depends(get_container),
):
    with c.db.read() as conn:
        row = conn.execute(
            """
            SELECT o.id FROM objects o
            JOIN buckets b ON b.id = o.bucket_id
            WHERE b.workspace_id = ? AND b.name = ? AND o.object_key = ? AND o.is_deleted = 0
            """,
            (actor.workspace_id, bucket_name, object_key),
        ).fetchone()
    if row:
        try:
            c.storage.soft_delete_object(actor.workspace_id, row["id"])
        except ObjectNotFoundError:
            pass
    return Response(status_code=204)
