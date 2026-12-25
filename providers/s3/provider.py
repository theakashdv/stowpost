"""S3-compatible storage provider using AWS Signature Version 4 over httpx."""

from __future__ import annotations

import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import AsyncIterator, BinaryIO
from urllib.parse import quote, urlparse

import defusedxml.ElementTree as ET
import httpx

from core.storage.base import (
    ObjectNotFoundError,
    ProviderCapabilities,
    ProviderHealth,
    ProviderUnavailableError,
    ProviderUsage,
    StorageObjectMeta,
    StorageProvider,
)

CHUNK_SIZE = 65536


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _sigv4_key(secret_key: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    k_date = _hmac_sha256(f"AWS4{secret_key}".encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    return _hmac_sha256(k_service, "aws4_request")


class S3StorageProvider(StorageProvider):
    """S3-compatible object storage adapter (MinIO, SeaweedFS, Garage, Cloudflare R2, AWS S3)."""

    CAPABILITIES = ProviderCapabilities(
        supports_range_read=True,
        supports_multipart_upload=True,
        supports_server_copy=True,
        supports_public_serving=True,
        supports_versioning=True,
        supports_deletion=True,
        max_object_bytes=5 * 1024 * 1024 * 1024 * 1024,
        provider_kind="s3",
    )

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
        path_style: bool = True,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.endpoint_url = endpoint_url.rstrip("/")
        self.bucket = bucket.strip("/")
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region or "us-east-1"
        self.path_style = path_style
        self.timeout_seconds = timeout_seconds
        self.capabilities = self.CAPABILITIES

    def _build_url_and_path(self, key: str = "") -> tuple[str, str]:
        clean_key = key.lstrip("/")
        parsed = urlparse(self.endpoint_url)
        base_path = parsed.path.rstrip("/")
        if self.path_style:
            uri_path = f"{base_path}/{self.bucket}" + (f"/{quote(clean_key, safe='/~-_.')}" if clean_key else "")
            url = f"{parsed.scheme}://{parsed.netloc}{uri_path}"
        else:
            host = f"{self.bucket}.{parsed.netloc}"
            uri_path = f"{base_path}/{quote(clean_key, safe='/~-_.')}" if clean_key else f"{base_path}/"
            url = f"{parsed.scheme}://{host}{uri_path}"
        return url, uri_path or "/"

    def _signed_headers(
        self,
        method: str,
        uri_path: str,
        query: dict[str, str] | None = None,
        payload_hash: str = "UNSIGNED-PAYLOAD",
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[str, dict[str, str]]:
        now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        parsed = urlparse(self.endpoint_url)
        host = parsed.netloc if self.path_style else f"{self.bucket}.{parsed.netloc}"

        headers: dict[str, str] = {
            "host": host,
            "x-amz-date": amz_date,
            "x-amz-content-sha256": payload_hash,
        }
        if extra_headers:
            for k, v in extra_headers.items():
                headers[k.lower()] = v

        canonical_query = ""
        if query:
            pairs = sorted((quote(k, safe="-_.~"), quote(v, safe="-_.~")) for k, v in query.items())
            canonical_query = "&".join(f"{k}={v}" for k, v in pairs)

        signed_keys = sorted(headers.keys())
        canonical_headers = "".join(f"{k}:{headers[k].strip()}\n" for k in signed_keys)
        signed_headers_str = ";".join(signed_keys)
        canonical_request = "\n".join(
            [method.upper(), uri_path, canonical_query, canonical_headers, signed_headers_str, payload_hash]
        )

        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()]
        )
        signing_key = _sigv4_key(self.secret_key, date_stamp, self.region, "s3")
        signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

        auth = (
            f"AWS4-HMAC-SHA256 Credential={self.access_key}/{scope}, "
            f"SignedHeaders={signed_headers_str}, Signature={signature}"
        )
        out_headers = dict(headers)
        out_headers["Authorization"] = auth
        return canonical_query, out_headers

    async def _request(
        self,
        method: str,
        key: str = "",
        *,
        query: dict[str, str] | None = None,
        content: bytes | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        url, uri_path = self._build_url_and_path(key)
        payload_hash = hashlib.sha256(content).hexdigest() if content is not None else hashlib.sha256(b"").hexdigest()
        canonical_query, headers = self._signed_headers(
            method, uri_path, query=query, payload_hash=payload_hash, extra_headers=extra_headers
        )
        full_url = f"{url}?{canonical_query}" if canonical_query else url
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.request(method, full_url, headers=headers, content=content)
            return resp
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(f"S3 endpoint unreachable: {exc}") from exc

    async def put_object(
        self, physical_key: str, data: BinaryIO | bytes, content_length: int | None = None
    ) -> StorageObjectMeta:
        body = data if isinstance(data, (bytes, bytearray)) else data.read()
        sha = hashlib.sha256(body).hexdigest()
        resp = await self._request("PUT", physical_key, content=bytes(body))
        if resp.status_code not in (200, 201):
            raise ProviderUnavailableError(f"S3 PutObject failed ({resp.status_code}): {resp.text[:200]}")
        etag = resp.headers.get("etag", sha[:32]).strip('"')
        return StorageObjectMeta(physical_key=physical_key, size_bytes=len(body), sha256=sha, etag=etag)

    async def get_object(self, physical_key: str) -> AsyncIterator[bytes]:
        url, uri_path = self._build_url_and_path(physical_key)
        _, headers = self._signed_headers("GET", uri_path, payload_hash=hashlib.sha256(b"").hexdigest())

        async def _stream() -> AsyncIterator[bytes]:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                async with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code == 404:
                        raise ObjectNotFoundError(f"S3 object not found: {physical_key}")
                    if resp.status_code >= 400:
                        raise ProviderUnavailableError(f"S3 GetObject failed ({resp.status_code})")
                    async for chunk in resp.aiter_bytes(CHUNK_SIZE):
                        yield chunk

        return _stream()

    async def head_object(self, physical_key: str) -> StorageObjectMeta:
        resp = await self._request("HEAD", physical_key)
        if resp.status_code == 404:
            raise ObjectNotFoundError(f"S3 object not found: {physical_key}")
        if resp.status_code >= 400:
            raise ProviderUnavailableError(f"S3 HeadObject failed ({resp.status_code})")
        return StorageObjectMeta(
            physical_key=physical_key,
            size_bytes=int(resp.headers.get("content-length", "0")),
            sha256=None,
            etag=resp.headers.get("etag", "").strip('"') or None,
        )

    async def delete_object(self, physical_key: str) -> None:
        resp = await self._request("DELETE", physical_key)
        if resp.status_code not in (200, 204, 404):
            raise ProviderUnavailableError(f"S3 DeleteObject failed ({resp.status_code})")

    async def copy_object(self, source_key: str, dest_key: str) -> StorageObjectMeta:
        copy_source = f"/{self.bucket}/{quote(source_key.lstrip('/'), safe='/~-_.')}"
        resp = await self._request("PUT", dest_key, extra_headers={"x-amz-copy-source": copy_source})
        if resp.status_code >= 400:
            raise ProviderUnavailableError(f"S3 CopyObject failed ({resp.status_code}): {resp.text[:200]}")
        return await self.head_object(dest_key)

    async def list_objects(self, prefix: str = "", limit: int = 1000) -> list[StorageObjectMeta]:
        resp = await self._request("GET", "", query={"list-type": "2", "prefix": prefix, "max-keys": str(limit)})
        if resp.status_code >= 400:
            raise ProviderUnavailableError(f"S3 ListObjects failed ({resp.status_code})")
        root = ET.fromstring(resp.text)
        items: list[StorageObjectMeta] = []
        for node in root.iter():
            if node.tag.endswith("Contents"):
                key_el = next((c for c in node if c.tag.endswith("Key")), None)
                size_el = next((c for c in node if c.tag.endswith("Size")), None)
                etag_el = next((c for c in node if c.tag.endswith("ETag")), None)
                if key_el is not None and key_el.text:
                    items.append(
                        StorageObjectMeta(
                            physical_key=key_el.text,
                            size_bytes=int(size_el.text) if size_el is not None and size_el.text else 0,
                            sha256=None,
                            etag=(etag_el.text or "").strip('"') if etag_el is not None else None,
                        )
                    )
        return items

    async def read_range(self, physical_key: str, start: int, end_inclusive: int) -> AsyncIterator[bytes]:
        url, uri_path = self._build_url_and_path(physical_key)
        _, headers = self._signed_headers(
            "GET",
            uri_path,
            payload_hash=hashlib.sha256(b"").hexdigest(),
            extra_headers={"range": f"bytes={start}-{end_inclusive}"},
        )

        async def _stream() -> AsyncIterator[bytes]:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                async with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code == 404:
                        raise ObjectNotFoundError(f"S3 object not found: {physical_key}")
                    if resp.status_code not in (200, 206):
                        raise ProviderUnavailableError(f"S3 ReadRange failed ({resp.status_code})")
                    async for chunk in resp.aiter_bytes(CHUNK_SIZE):
                        yield chunk

        return _stream()

    async def initiate_multipart_upload(self, physical_key: str) -> str:
        resp = await self._request("POST", physical_key, query={"uploads": ""})
        if resp.status_code >= 400:
            raise ProviderUnavailableError(f"S3 CreateMultipartUpload failed ({resp.status_code})")
        root = ET.fromstring(resp.text)
        for node in root.iter():
            if node.tag.endswith("UploadId") and node.text:
                return node.text
        raise ProviderUnavailableError("S3 CreateMultipartUpload returned no UploadId")

    async def upload_part(self, physical_key: str, upload_id: str, part_number: int, data: bytes) -> StorageObjectMeta:
        resp = await self._request(
            "PUT",
            physical_key,
            query={"partNumber": str(part_number), "uploadId": upload_id},
            content=data,
        )
        if resp.status_code >= 400:
            raise ProviderUnavailableError(f"S3 UploadPart failed ({resp.status_code})")
        return StorageObjectMeta(
            physical_key=physical_key,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            etag=resp.headers.get("etag", "").strip('"'),
        )

    async def complete_multipart_upload(
        self, physical_key: str, upload_id: str, parts: list[tuple[int, str]]
    ) -> StorageObjectMeta:
        parts_xml = "".join(
            f"<Part><PartNumber>{num}</PartNumber><ETag>\"{etag.strip('\"')}\"</ETag></Part>"
            for num, etag in sorted(parts, key=lambda x: x[0])
        )
        body = f"<CompleteMultipartUpload>{parts_xml}</CompleteMultipartUpload>".encode("utf-8")
        resp = await self._request("POST", physical_key, query={"uploadId": upload_id}, content=body)
        if resp.status_code >= 400:
            raise ProviderUnavailableError(f"S3 CompleteMultipartUpload failed ({resp.status_code})")
        return await self.head_object(physical_key)

    async def abort_multipart_upload(self, physical_key: str, upload_id: str) -> None:
        await self._request("DELETE", physical_key, query={"uploadId": upload_id})

    async def check_health(self) -> ProviderHealth:
        started = time.perf_counter()
        try:
            resp = await self._request("GET", "", query={"list-type": "2", "max-keys": "1"})
            latency = round((time.perf_counter() - started) * 1000, 2)
            if resp.status_code < 400:
                return ProviderHealth("healthy", f"S3 bucket '{self.bucket}' reachable", latency)
            return ProviderHealth("degraded", f"HTTP {resp.status_code}", latency)
        except Exception as exc:
            return ProviderHealth("unavailable", str(exc), round((time.perf_counter() - started) * 1000, 2))

    async def get_usage(self) -> ProviderUsage:
        items = await self.list_objects(limit=10000)
        return ProviderUsage(used_bytes=sum(i.size_bytes for i in items), available_bytes=None, object_count=len(items))

    async def verify_integrity(self, physical_key: str, expected_sha256: str) -> bool:
        digest = hashlib.sha256()
        try:
            stream = await self.get_object(physical_key)
            async for chunk in stream:
                digest.update(chunk)
            return digest.hexdigest() == expected_sha256.lower()
        except ObjectNotFoundError:
            return False
