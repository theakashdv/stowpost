"""Bounded image transformation, format negotiation, presets, and deterministic variant cache."""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from core.config import StowpostConfig
from core.metadata.db import Database, utcnow_iso

logger = logging.getLogger("stowpost.media.images")

ALLOWED_FORMATS = {"auto", "original", "jpeg", "jpg", "png", "webp", "avif"}
ALLOWED_FITS = {"contain", "cover", "scale-down"}

IMAGE_PRESETS: dict[str, dict[str, object]] = {
    "thumbnail": {"w": 240, "h": 240, "fit": "cover", "format": "webp", "q": 78},
    "card": {"w": 640, "h": 480, "fit": "contain", "format": "webp", "q": 82},
    "hero": {"w": 1280, "h": 720, "fit": "cover", "format": "webp", "q": 85},
}

_FORMAT_TO_MIME = {
    "jpeg": ("JPEG", "image/jpeg"),
    "jpg": ("JPEG", "image/jpeg"),
    "png": ("PNG", "image/png"),
    "webp": ("WEBP", "image/webp"),
    "avif": ("AVIF", "image/avif"),
}


@dataclass(frozen=True, slots=True)
class ImageTransformRequest:
    width: int | None = None
    height: int | None = None
    fit: str = "contain"
    fmt: str = "auto"
    quality: int = 82
    strip_metadata: bool = True


def negotiate_format(requested: str, accept_header: str, original_mime: str) -> str:
    fmt = (requested or "auto").lower().strip()
    if fmt not in ALLOWED_FORMATS:
        raise ValueError(f"Unsupported image format: {fmt}")
    if fmt == "jpg":
        fmt = "jpeg"
    if fmt == "auto":
        accept = (accept_header or "").lower()
        if "image/avif" in accept:
            return "avif"
        if "image/webp" in accept:
            return "webp"
        if "png" in original_mime:
            return "png"
        return "jpeg"
    return fmt


class ImageService:
    """Transforms and caches images with strict pixel/dimension/memory bounds."""

    def __init__(self, config: StowpostConfig, db: Database) -> None:
        self.config = config
        self.db = db
        self.cache_root = config.media_cache_root / "images"
        self.cache_root.mkdir(parents=True, exist_ok=True)
        Image.MAX_IMAGE_PIXELS = config.max_image_pixels

    def validate_request(self, req: ImageTransformRequest) -> None:
        if req.width is not None and not (1 <= req.width <= self.config.max_image_dimension):
            raise ValueError(f"width must be between 1 and {self.config.max_image_dimension}")
        if req.height is not None and not (1 <= req.height <= self.config.max_image_dimension):
            raise ValueError(f"height must be between 1 and {self.config.max_image_dimension}")
        if req.fit not in ALLOWED_FITS:
            raise ValueError(f"fit must be one of {sorted(ALLOWED_FITS)}")
        if not (1 <= req.quality <= 100):
            raise ValueError("quality must be between 1 and 100")

    def invalidate_object(self, object_id: str) -> None:
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT mv.id, mv.cache_path FROM media_variants mv
                JOIN media_assets ma ON ma.id = mv.asset_id
                WHERE ma.object_id = ?
                """,
                (object_id,),
            ).fetchall()
            for r in rows:
                Path(r["cache_path"]).unlink(missing_ok=True)
                conn.execute("DELETE FROM media_variants WHERE id = ?", (r["id"],))

    @staticmethod
    def _variant_key(version_id: str, req: ImageTransformRequest, target_fmt: str) -> str:
        spec = (
            f"{version_id}:{req.width or 0}x{req.height or 0}:{req.fit}:{target_fmt}"
            f":q{req.quality}:s{int(req.strip_metadata)}"
        )
        return hashlib.sha256(spec.encode("utf-8")).hexdigest()

    def get_cached_variant(
        self,
        *,
        object_id: str,
        version_id: str,
        original_mime: str,
        req: ImageTransformRequest,
        accept_header: str = "",
    ) -> tuple[bytes, str, str] | None:
        """Check deterministic variant cache BEFORE reading original bytes from storage."""
        self.validate_request(req)
        target_fmt = negotiate_format(req.fmt, accept_header, original_mime)
        if original_mime == "image/svg+xml" or target_fmt == "original":
            return None
        variant_key = self._variant_key(version_id, req, target_fmt)
        with self.db.read() as conn:
            row = conn.execute(
                """
                SELECT mv.cache_path, mv.etag, mv.format FROM media_variants mv
                JOIN media_assets ma ON ma.id = mv.asset_id
                WHERE ma.object_id = ? AND mv.variant_key = ?
                """,
                (object_id, variant_key),
            ).fetchone()
        if row and Path(row["cache_path"]).is_file():
            cached_bytes = Path(row["cache_path"]).read_bytes()
            mime = _FORMAT_TO_MIME.get(row["format"], ("WEBP", "image/webp"))[1]
            return cached_bytes, mime, row["etag"]
        return None

    async def render_variant(
        self,
        *,
        object_id: str,
        workspace_id: str,
        version_id: str,
        original_bytes: bytes,
        original_mime: str,
        req: ImageTransformRequest,
        accept_header: str = "",
    ) -> tuple[bytes, str, str, bool]:
        """Returns (payload_bytes, content_type, etag, cache_hit)."""
        self.validate_request(req)
        target_fmt = negotiate_format(req.fmt, accept_header, original_mime)

        if original_mime == "image/svg+xml" or target_fmt == "original":
            etag = hashlib.sha256(original_bytes).hexdigest()[:32]
            return original_bytes, original_mime, etag, False

        cached = await asyncio.to_thread(
            lambda: self.get_cached_variant(
                object_id=object_id,
                version_id=version_id,
                original_mime=original_mime,
                req=req,
                accept_header=accept_header,
            )
        )
        if cached is not None:
            return cached[0], cached[1], cached[2], True

        variant_key = self._variant_key(version_id, req, target_fmt)

        def _transform() -> tuple[bytes, str, str, int, int]:
            with Image.open(io.BytesIO(original_bytes)) as img:
                img = ImageOps.exif_transpose(img)
                src_w, src_h = img.size
                if src_w * src_h > self.config.max_image_pixels:
                    raise ValueError("Source image exceeds maximum decoded pixel limit")

                target_w = req.width
                target_h = req.height
                if target_w is not None or target_h is not None:
                    w = target_w or max(1, round(src_w * (target_h / src_h)))  # type: ignore[operator]
                    h = target_h or max(1, round(src_h * (target_w / src_w)))  # type: ignore[operator]
                    if req.fit == "scale-down":
                        if src_w > w or src_h > h:
                            img.thumbnail((w, h), Image.Resampling.LANCZOS)
                    elif req.fit == "cover":
                        img = ImageOps.fit(img, (w, h), method=Image.Resampling.LANCZOS)
                    else:
                        img.thumbnail((w, h), Image.Resampling.LANCZOS)

                actual_fmt = target_fmt
                pil_fmt, mime_type = _FORMAT_TO_MIME.get(actual_fmt, ("WEBP", "image/webp"))
                if pil_fmt == "JPEG" and img.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGB", img.size, (255, 255, 255))
                    rgba = img.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[-1])
                    img = bg
                elif pil_fmt == "JPEG" and img.mode != "RGB":
                    img = img.convert("RGB")

                buf = io.BytesIO()
                save_kwargs: dict[str, object] = {"quality": req.quality}
                if pil_fmt == "PNG":
                    save_kwargs = {"optimize": True}
                if not req.strip_metadata and "exif" in img.info:
                    save_kwargs["exif"] = img.info["exif"]

                try:
                    img.save(buf, format=pil_fmt, **save_kwargs)
                except Exception as exc:
                    logger.warning("Format %s encode unavailable (%s); falling back to webp", pil_fmt, exc)
                    buf = io.BytesIO()
                    actual_fmt = "webp"
                    mime_type = "image/webp"
                    img.save(buf, format="WEBP", quality=req.quality)
                return buf.getvalue(), actual_fmt, mime_type, img.size[0], img.size[1]

        out_bytes, actual_fmt, mime_type, final_w, final_h = await asyncio.to_thread(_transform)
        etag = hashlib.sha256(out_bytes).hexdigest()[:32]
        cache_file = self.cache_root / f"{object_id}_{variant_key}.{actual_fmt}"
        await asyncio.to_thread(cache_file.write_bytes, out_bytes)
        now = utcnow_iso()

        with self.db.transaction() as conn:
            asset = conn.execute("SELECT id FROM media_assets WHERE object_id = ?", (object_id,)).fetchone()
            if not asset:
                asset_id = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO media_assets (id, object_id, workspace_id, media_kind, width, height, processing_status, probe_json, created_at, updated_at)
                    VALUES (?, ?, ?, 'image', ?, ?, 'ready', '{}', ?, ?)
                    """,
                    (asset_id, object_id, workspace_id, final_w, final_h, now, now),
                )
            else:
                asset_id = asset["id"]
            conn.execute(
                """
                INSERT OR REPLACE INTO media_variants
                (id, asset_id, variant_key, format, width, height, quality, size_bytes, cache_path, etag, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), asset_id, variant_key, actual_fmt, final_w, final_h, req.quality, len(out_bytes), str(cache_file), etag, now),
            )
        return out_bytes, mime_type, etag, False
