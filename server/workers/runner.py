"""Durable background worker queue with crash recovery, exponential backoff, and dead-letter handling."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.config import StowpostConfig
from core.lifecycle.backup import BackupService
from core.lifecycle.gc import LifecycleGarbageCollector
from core.media.video import VideoService
from core.metadata.db import Database, utcnow_iso
from core.permissions.auth import SecretBox
from core.storage.service import StorageService
from providers.factory import ProviderRegistry

logger = logging.getLogger("stowpost.worker")


class JobWorker:
    """Executes queued media, GC, backup, sync, and lifecycle jobs reliably."""

    def __init__(
        self,
        config: StowpostConfig,
        db: Database,
        storage: StorageService,
        video: VideoService,
        gc: LifecycleGarbageCollector,
        backups: BackupService,
    ) -> None:
        self.config = config
        self.db = db
        self.storage = storage
        self.video = video
        self.gc = gc
        self.backups = backups
        self._stop = asyncio.Event()
        self.recover_interrupted_jobs()

    def recover_interrupted_jobs(self) -> int:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE processing_jobs SET status = 'queued', run_after = ?, updated_at = ? WHERE status = 'running'",
                (now, now),
            )
            return cur.rowcount

    def enqueue(self, workspace_id: str, job_type: str, payload: dict[str, object], max_attempts: int = 3) -> str:
        jid = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO processing_jobs
                (id, workspace_id, job_type, payload_json, status, attempts, max_attempts, run_after, error_message, result_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'queued', 0, ?, ?, NULL, NULL, ?, ?)
                """,
                (jid, workspace_id, job_type, json.dumps(payload), max_attempts, now, now, now),
            )
        return jid

    async def process_one(self) -> bool:
        now = utcnow_iso()
        job = None
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT * FROM processing_jobs
                WHERE status = 'queued' AND run_after <= ?
                ORDER BY created_at ASC LIMIT 1
                """,
                (now,),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE processing_jobs SET status = 'running', attempts = attempts + 1, updated_at = ? WHERE id = ?",
                    (now, row["id"]),
                )
                job = dict(row)

        if not job:
            return False

        try:
            payload = json.loads(job["payload_json"])
            jtype = job["job_type"]
            if jtype == "video_transcode":
                obj_id = str(payload["object_id"])
                _, stream = await self.storage.open_object_stream(obj_id, job["workspace_id"])
                with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
                    async for chunk in stream:
                        tmp.write(chunk)
                    tmp_path = Path(tmp.name)
                try:
                    result = await self.video.generate_hls_and_record(
                        object_id=obj_id, workspace_id=job["workspace_id"], media_path=tmp_path
                    )
                finally:
                    tmp_path.unlink(missing_ok=True)
            elif jtype == "temp_gc":
                result = await self.gc.collect_expired()
            elif jtype == "backup_create":
                result = await self.backups.create_backup(payload.get("workspace_id"))
            else:
                raise ValueError(f"Unknown job type: {jtype}")

            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE processing_jobs SET status = 'completed', result_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(result), utcnow_iso(), job["id"]),
                )
        except Exception as exc:
            logger.exception("Worker job %s (%s) failed", job["id"], job["job_type"])
            attempts = int(job["attempts"]) + 1
            max_attempts = int(job["max_attempts"])
            if attempts >= max_attempts:
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE processing_jobs SET status = 'dead_letter', error_message = ?, updated_at = ? WHERE id = ?",
                        (str(exc)[:1000], utcnow_iso(), job["id"]),
                    )
            else:
                delay = min(300, (2**attempts) + random.uniform(0.1, 1.0))
                run_after = (datetime.now(timezone.utc) + timedelta(seconds=delay)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE processing_jobs SET status = 'queued', run_after = ?, error_message = ?, updated_at = ? WHERE id = ?",
                        (run_after, str(exc)[:1000], utcnow_iso(), job["id"]),
                    )
        return True

    async def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                did_work = await self.process_one()
                if not did_work:
                    try:
                        await asyncio.wait_for(self._stop.wait(), timeout=self.config.worker_poll_interval_sec)
                    except asyncio.TimeoutError:
                        await self.gc.collect_expired()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unhandled exception in background worker loop; continuing after backoff")
                await asyncio.sleep(1.0)

    def stop(self) -> None:
        self._stop.set()


def run_cli() -> None:
    cfg = StowpostConfig()
    cfg.ensure_directories()
    db = Database(cfg)
    db.migrate()
    secrets = SecretBox(cfg)
    providers = ProviderRegistry(db, secrets)
    storage = StorageService(cfg, db, providers)
    video = VideoService(cfg, db)
    gc = LifecycleGarbageCollector(cfg, db, providers)
    backups = BackupService(cfg, db, providers)
    worker = JobWorker(cfg, db, storage, video, gc, backups)
    asyncio.run(worker.run_forever())
