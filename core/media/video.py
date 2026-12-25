"""Video inspection (ffprobe), adaptive HLS transcoding (ffmpeg), poster extraction, and HTTP Range math."""

from __future__ import annotations

import asyncio
import json
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from core.config import StowpostConfig
from core.metadata.db import Database, utcnow_iso

HLS_LADDER = [
    ("360p", 360, "800k", "96k"),
    ("480p", 480, "1400k", "128k"),
    ("720p", 720, "2800k", "128k"),
    ("1080p", 1080, "5000k", "192k"),
    ("1440p", 1440, "9000k", "192k"),
    ("2160p", 2160, "16000k", "256k"),
]


class RangeNotSatisfiableError(ValueError):
    """Raised when an HTTP Range header cannot be satisfied for the given file size."""


@dataclass(frozen=True, slots=True)
class ByteRange:
    start: int
    end_inclusive: int

    @property
    def length(self) -> int:
        return self.end_inclusive - self.start + 1


def parse_http_range(range_header: str, total_size: int) -> ByteRange:
    """Parse single-range HTTP Range headers per RFC 9110."""
    if total_size <= 0:
        raise RangeNotSatisfiableError("Empty resource")
    value = range_header.strip()
    if not value.lower().startswith("bytes="):
        raise RangeNotSatisfiableError("Only bytes range unit is supported")
    spec = value[6:].strip()
    if "," in spec or "-" not in spec:
        raise RangeNotSatisfiableError("Invalid or multi-part range")
    start_str, end_str = spec.split("-", 1)
    start_str = start_str.strip()
    end_str = end_str.strip()

    if not start_str:
        # Suffix range: bytes=-500
        if not end_str.isdigit():
            raise RangeNotSatisfiableError("Invalid suffix range")
        suffix = int(end_str)
        if suffix <= 0:
            raise RangeNotSatisfiableError("Zero suffix range")
        start = max(0, total_size - suffix)
        end = total_size - 1
        return ByteRange(start, end)

    if not start_str.isdigit():
        raise RangeNotSatisfiableError("Invalid range start")
    start = int(start_str)
    if start >= total_size:
        raise RangeNotSatisfiableError("Range start exceeds resource length")
    if not end_str:
        return ByteRange(start, total_size - 1)
    if not end_str.isdigit():
        raise RangeNotSatisfiableError("Invalid range end")
    end = min(int(end_str), total_size - 1)
    if end < start:
        raise RangeNotSatisfiableError("Range end precedes start")
    return ByteRange(start, end)


class VideoService:
    """FFprobe metadata inspection, poster extraction, and non-upscaling HLS generation."""

    def __init__(self, config: StowpostConfig, db: Database) -> None:
        self.config = config
        self.db = db
        self.hls_root = config.media_cache_root / "hls"
        self.posters_root = config.media_cache_root / "posters"
        self.hls_root.mkdir(parents=True, exist_ok=True)
        self.posters_root.mkdir(parents=True, exist_ok=True)

    async def probe_file(self, media_path: Path) -> dict[str, object]:
        if not self.config.ffprobe_path:
            return {"probed": False, "reason": "ffprobe binary not configured"}

        def _run() -> dict[str, object]:
            proc = subprocess.run(
                [
                    self.config.ffprobe_path,
                    "-v",
                    "quiet",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    str(media_path),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode != 0:
                return {"probed": False, "error": proc.stderr[:300]}
            parsed = json.loads(proc.stdout or "{}")
            v_stream = next((s for s in parsed.get("streams", []) if s.get("codec_type") == "video"), None)
            a_stream = next((s for s in parsed.get("streams", []) if s.get("codec_type") == "audio"), None)
            fmt = parsed.get("format", {})
            return {
                "probed": True,
                "width": int(v_stream["width"]) if v_stream and v_stream.get("width") else None,
                "height": int(v_stream["height"]) if v_stream and v_stream.get("height") else None,
                "codec_video": v_stream.get("codec_name") if v_stream else None,
                "codec_audio": a_stream.get("codec_name") if a_stream else None,
                "duration_seconds": float(fmt["duration"]) if fmt.get("duration") else None,
                "format_name": fmt.get("format_name"),
            }

        return await asyncio.to_thread(_run)

    async def generate_poster(self, media_path: Path, object_id: str) -> Path | None:
        if not self.config.ffmpeg_path:
            return None
        poster_path = self.posters_root / f"{object_id}.jpg"

        def _run() -> Path | None:
            proc = subprocess.run(
                [
                    self.config.ffmpeg_path,
                    "-y",
                    "-ss",
                    "0.5",
                    "-i",
                    str(media_path),
                    "-vframes",
                    "1",
                    "-vf",
                    "scale='min(1280,iw)':-2",
                    "-q:v",
                    "3",
                    str(poster_path),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return poster_path if proc.returncode == 0 and poster_path.is_file() else None

        return await asyncio.to_thread(_run)

    async def generate_hls_and_record(
        self, *, object_id: str, workspace_id: str, media_path: Path
    ) -> dict[str, object]:
        probe = await self.probe_file(media_path)
        poster = await self.generate_poster(media_path, object_id)
        src_height = int(probe.get("height") or 360)
        has_audio = bool(probe.get("codec_audio"))

        # Select ladder rungs <= source height (never upscale); always include at least 360p fallback
        rungs = [r for r in HLS_LADDER if r[1] <= src_height] or [HLS_LADDER[0]]
        # Keep generated variants bounded (up to 3 rungs for fast local default)
        if len(rungs) > 3:
            rungs = [rungs[0], rungs[len(rungs) // 2], rungs[-1]]

        out_dir = self.hls_root / object_id
        out_dir.mkdir(parents=True, exist_ok=True)
        master_lines = ["#EXTM3U", "#EXT-X-VERSION:3"]

        if self.config.ffmpeg_path:
            for label, target_h, v_bitrate, a_bitrate in rungs:
                rung_dir = out_dir / label
                rung_dir.mkdir(parents=True, exist_ok=True)
                playlist_path = rung_dir / "index.m3u8"
                seg_pattern = str(rung_dir / "seg_%03d.ts")

                def _transcode_rung() -> bool:
                    cmd = [
                        self.config.ffmpeg_path or "ffmpeg",
                        "-y",
                        "-i",
                        str(media_path),
                        "-vf",
                        f"scale=-2:{min(target_h, src_height)}",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-b:v",
                        v_bitrate,
                        "-g",
                        "48",
                        "-keyint_min",
                        "48",
                    ]
                    if has_audio:
                        cmd.extend(["-c:a", "aac", "-b:a", a_bitrate])
                    else:
                        cmd.append("-an")
                    cmd.extend(
                        [
                            "-f",
                            "hls",
                            "-hls_time",
                            "2",
                            "-hls_playlist_type",
                            "vod",
                            "-hls_segment_filename",
                            seg_pattern,
                            str(playlist_path),
                        ]
                    )
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
                    return proc.returncode == 0 and playlist_path.is_file()

                ok = await asyncio.to_thread(_transcode_rung)
                if ok:
                    bw = int(v_bitrate.rstrip("k")) * 1000
                    master_lines.append(f"#EXT-X-STREAM-INF:BANDWIDTH={bw},NAME=\"{label}\"")
                    master_lines.append(f"{label}/index.m3u8")

        master_path = out_dir / "master.m3u8"
        if len(master_lines) > 2:
            master_path.write_text("\n".join(master_lines) + "\n", encoding="utf-8")
        else:
            master_path = None  # type: ignore[assignment]

        now = utcnow_iso()
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT id FROM media_assets WHERE object_id = ?", (object_id,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE media_assets
                    SET width = ?, height = ?, duration_seconds = ?, codec_video = ?, codec_audio = ?,
                        hls_manifest_path = ?, processing_status = 'ready', probe_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        probe.get("width"),
                        probe.get("height"),
                        probe.get("duration_seconds"),
                        probe.get("codec_video"),
                        probe.get("codec_audio"),
                        str(master_path) if master_path else None,
                        json.dumps(probe),
                        now,
                        existing["id"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO media_assets
                    (id, object_id, workspace_id, media_kind, width, height, duration_seconds, codec_video, codec_audio,
                     faststart, poster_object_id, hls_manifest_path, processing_status, probe_json, created_at, updated_at)
                    VALUES (?, ?, ?, 'video', ?, ?, ?, ?, ?, 1, NULL, ?, 'ready', ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        object_id,
                        workspace_id,
                        probe.get("width"),
                        probe.get("height"),
                        probe.get("duration_seconds"),
                        probe.get("codec_video"),
                        probe.get("codec_audio"),
                        str(master_path) if master_path else None,
                        json.dumps(probe),
                        now,
                        now,
                    ),
                )

        return {
            "object_id": object_id,
            "probe": probe,
            "poster_path": str(poster) if poster else None,
            "hls_manifest_path": str(master_path) if master_path else None,
            "variants": [r[0] for r in rungs] if master_path else [],
        }
