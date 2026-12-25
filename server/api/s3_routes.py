"""Explicitly documented S3-compatible REST API subset under /s3."""

from __future__ import annotations

import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote
from xml.sax.saxutils import escape

import defusedxml.ElementTree as ET
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from core.media.video import RangeNotSatisfiableError, parse_http_range
from core.metadata.db import utcnow_iso
from core.permissions.auth import Actor
from core.storage.base import ObjectNotFoundError, ProviderUnavailableError
from server.api.deps import get_container, require_actor, require_writer
from server.api.state import AppContainer

router = APIRouter(prefix="/s3", tags=["s3-compatible"])


def _escape_like(prefix: str) -> str:
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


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
    marker = request.query_params.get("continuation-token", "")
    try:
        max_keys = min(1000, max(1, int(request.query_params.get("max-keys", "1000"))))
    except ValueError:
        return _s3_error("InvalidArgument", "max-keys must be an integer", 400)

    now = utcnow_iso()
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
            WHERE bucket_id = ? AND is_deleted = 0
              AND (expires_at IS NULL OR expires_at > ?)
              AND object_key LIKE ? ESCAPE '\\'
              AND object_key > ?
            ORDER BY object_key ASC LIMIT ?
            """,
            (bucket["id"], now, _escape_like(prefix), marker, max_keys + 1),
        ).fetchall()

    is_truncated = len(rows) > max_keys
    page_rows = rows[:max_keys]
    next_token_xml = (
        f"<NextContinuationToken>{escape(page_rows[-1]['object_key'])}</NextContinuationToken>"
        if is_truncated and page_rows
        else ""
    )
    contents_xml = "".join(
        f"<Contents><Key>{escape(r['object_key'])}</Key><LastModified>{escape(r['updated_at'])}</LastModified>"
        f"<ETag>\"{escape(r['etag'])}\"</ETag><Size>{r['size_bytes']}</Size><StorageClass>STANDARD</StorageClass></Contents>"
        for r in page_rows
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        f"<Name>{escape(bucket_name)}</Name><Prefix>{escape(prefix)}</Prefix>"
        f"<KeyCount>{len(page_rows)}</KeyCount><MaxKeys>{max_keys}</MaxKeys>"
        f"<IsTruncated>{'true' if is_truncated else 'false'}</IsTruncated>{next_token_xml}"
        f"{contents_xml}</ListBucketResult>"
    )
    return _xml_response(xml)


@router.put("/{bucket_name}")
async def s3_create_bucket(
    bucket_name: str,
    actor: Actor = Depends(require_writer),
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
    except ProviderUnavailableError as exc:
        return _s3_error("ServiceUnavailable", str(exc), 503)
    except ValueError as exc:
        return _s3_error("InvalidBucketName", str(exc), 400)
    except Exception as exc:
        if "UNIQUE" in str(exc):
            return _s3_error("BucketAlreadyExists", f"Bucket '{bucket_name}' already exists", 409)
        return _s3_error("InternalError", str(exc), 500)
    return Response(status_code=200)


@router.post("/{bucket_name}/{object_key:path}")
async def s3_multipart_control(
    bucket_name: str,
    object_key: str,
    request: Request,
    actor: Actor = Depends(require_writer),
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
        now = utcnow_iso()
        exp = (datetime.now(timezone.utc) + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        with c.db.transaction() as conn:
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
        with c.db.read() as conn:
            up = conn.execute(
                """
                SELECT * FROM multipart_uploads
                WHERE id = ? AND workspace_id = ? AND bucket_id = ? AND object_key = ? AND status = 'initiated'
                """,
                (upload_id, actor.workspace_id, bucket["id"], object_key),
            ).fetchone()
        if not up:
            return _s3_error("NoSuchUpload", "Multipart upload not found or already completed", 404)

        body = await request.body()
        try:
            root = ET.fromstring(body.decode("utf-8"))
        except Exception:
            return _s3_error("MalformedXML", "Invalid CompleteMultipartUpload XML", 400)

        parts: list[tuple[int, str]] = []
        for part_el in root.findall("Part"):
            try:
                num = int(part_el.findtext("PartNumber") or "0")
            except ValueError:
                return _s3_error("InvalidPart", "PartNumber must be an integer", 400)
            etag = (part_el.findtext("ETag") or "").strip('"')
            parts.append((num, etag))

        provider = c.providers.get_provider(up["provider_id"], actor.workspace_id)
        await provider.complete_multipart_upload(object_key, upload_id, parts)
        stream = await provider.get_object(object_key)
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stage:
            async for chunk in stream:
                stage.write(chunk)
            stage.seek(0)
            await provider.delete_object(object_key)
            record = await c.storage.put_object(
                workspace_id=actor.workspace_id,
                bucket_id=bucket["id"],
                object_key=object_key,
                data=stage,
                provider_id=up["provider_id"],
            )
        with c.db.transaction() as conn:
            conn.execute(
                "UPDATE multipart_uploads SET status = 'completed', updated_at = ? WHERE id = ?",
                (utcnow_iso(), upload_id),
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
    actor: Actor = Depends(require_writer),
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
    part_num_raw = request.query_params.get("partNumber")
    if upload_id and part_num_raw:
        try:
            part_num = int(part_num_raw)
        except ValueError:
            return _s3_error("InvalidArgument", "partNumber must be an integer", 400)
        with c.db.read() as conn:
            up = conn.execute(
                "SELECT id, provider_id FROM multipart_uploads WHERE id = ? AND workspace_id = ? AND bucket_id = ? AND object_key = ? AND status = 'initiated'",
                (upload_id, actor.workspace_id, bucket["id"], object_key),
            ).fetchone()
        if not up:
            return _s3_error("NoSuchUpload", "Multipart upload not found", 404)
        body = await request.body()
        provider = c.providers.get_provider(up["provider_id"], actor.workspace_id)
        meta = await provider.upload_part(object_key, upload_id, part_num, body)
        return Response(status_code=200, headers={"ETag": f'"{meta.etag}"'})

    copy_source = request.headers.get("x-amz-copy-source")
    if copy_source:
        src_clean = unquote(copy_source).lstrip("/")
        src_bucket, _, src_key = src_clean.partition("/")
        with c.db.read() as conn:
            src_row = conn.execute(
                """
                SELECT o.id, o.mime_type FROM objects o
                JOIN buckets b ON b.id = o.bucket_id
                WHERE b.workspace_id = ? AND b.name = ? AND o.object_key = ? AND o.is_deleted = 0
                """,
                (actor.workspace_id, src_bucket, src_key),
            ).fetchone()
        if not src_row:
            return _s3_error("NoSuchKey", "Copy source not found", 404)
        _, stream = await c.storage.open_object_stream(src_row["id"], actor.workspace_id)
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stage:
            async for chunk in stream:
                stage.write(chunk)
            stage.seek(0)
            record = await c.storage.put_object(
                workspace_id=actor.workspace_id,
                bucket_id=bucket["id"],
                object_key=object_key,
                data=stage,
                mime_type=src_row["mime_type"],
            )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f"<CopyObjectResult><LastModified>{escape(str(record['updated_at']))}</LastModified>"
            f"<ETag>\"{escape(str(record['etag']))}\"</ETag></CopyObjectResult>"
        )
        return _xml_response(xml)

    content_type = request.headers.get("content-type")
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stage:
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > c.config.max_upload_bytes:
                return _s3_error("EntityTooLarge", "Upload exceeds maximum size", 413)
            stage.write(chunk)
        stage.seek(0)
        record = await c.storage.put_object(
            workspace_id=actor.workspace_id,
            bucket_id=bucket["id"],
            object_key=object_key,
            data=stage,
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
    now = utcnow_iso()
    with c.db.read() as conn:
        row = conn.execute(
            """
            SELECT o.id FROM objects o
            JOIN buckets b ON b.id = o.bucket_id
            WHERE b.workspace_id = ? AND b.name = ? AND o.object_key = ? AND o.is_deleted = 0
              AND (o.expires_at IS NULL OR o.expires_at > ?)
            """,
            (actor.workspace_id, bucket_name, object_key, now),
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
    request: Request,
    actor: Actor = Depends(require_writer),
    c: AppContainer = Depends(get_container),
):
    upload_id = request.query_params.get("uploadId")
    if upload_id:
        with c.db.read() as conn:
            up = conn.execute(
                """
                SELECT mu.* FROM multipart_uploads mu
                JOIN buckets b ON b.id = mu.bucket_id
                WHERE mu.id = ? AND mu.workspace_id = ? AND b.name = ? AND mu.object_key = ? AND mu.status = 'initiated'
                """,
                (upload_id, actor.workspace_id, bucket_name, object_key),
            ).fetchone()
        if not up:
            return _s3_error("NoSuchUpload", "Multipart upload not found", 404)
        provider = c.providers.get_provider(up["provider_id"], actor.workspace_id)
        await provider.abort_multipart_upload(object_key, upload_id)
        with c.db.transaction() as conn:
            conn.execute("UPDATE multipart_uploads SET status = 'aborted', updated_at = ? WHERE id = ?", (utcnow_iso(), upload_id))
        return Response(status_code=204)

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
