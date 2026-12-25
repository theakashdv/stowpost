"""Durable background worker queue with crash recovery, exponential backoff, and dead-letter handling."""

from __future__ import annotations

import asyncio
import json
import logging
import os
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

_DEFAULT_LEASE_SECONDS = 60
_DEFAULT_RENEW_SECONDS = 15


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
        *,
        worker_id: str | None = None,
        lease_seconds: int = _DEFAULT_LEASE_SECONDS,
    ) -> None:
        self.config = config
        self.db = db
        self.storage = storage
        self.video = video
        self.gc = gc
        self.backups = backups
        self.worker_id = worker_id or f"worker-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self.lease_seconds = max(5, lease_seconds)
        self._stop = asyncio.Event()
        self.recover_interrupted_jobs()

    def _lease_expiry_iso(self) -> str:
        return (datetime.now(timezone.utc) + timedelta(seconds=self.lease_seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    def recover_interrupted_jobs(self) -> int:
        """Reclaim only expired or unowned running leases without disrupting active sibling workers."""
        now = utcnow_iso()
        with self.db.transaction() as conn:
            dead_cur = conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'dead_letter', worker_id = NULL, lease_expires_at = NULL,
                    error_message = COALESCE(error_message, 'Lease expired after maximum attempts'), updated_at = ?
                WHERE status = 'running'
                  AND attempts >= max_attempts
                  AND (lease_expires_at IS NULL OR lease_expires_at <= ?)
                """,
                (now, now),
            )
            requeue_cur = conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'queued', worker_id = NULL, lease_expires_at = NULL, run_after = ?, updated_at = ?
                WHERE status = 'running'
                  AND attempts < max_attempts
                  AND (lease_expires_at IS NULL OR lease_expires_at <= ?)
                """,
                (now, now, now),
            )
            return dead_cur.rowcount + requeue_cur.rowcount

    def enqueue(
        self,
        workspace_id: str,
        job_type: str,
        payload: dict[str, object],
        max_attempts: int = 3,
        *,
        idempotency_key: str | None = None,
    ) -> str:
        if idempotency_key:
            with self.db.read() as conn:
                existing = conn.execute(
                    "SELECT id FROM processing_jobs WHERE workspace_id = ? AND idempotency_key = ?",
                    (workspace_id, idempotency_key),
                ).fetchone()
                if existing:
                    return str(existing["id"])
        jid = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            if idempotency_key:
                existing = conn.execute(
                    "SELECT id FROM processing_jobs WHERE workspace_id = ? AND idempotency_key = ?",
                    (workspace_id, idempotency_key),
                ).fetchone()
                if existing:
                    return str(existing["id"])
            conn.execute(
                """
                INSERT INTO processing_jobs
                (id, workspace_id, job_type, payload_json, status, attempts, max_attempts, run_after, error_message, result_json, idempotency_key, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'queued', 0, ?, ?, NULL, NULL, ?, ?, ?)
                """,
                (jid, workspace_id, job_type, json.dumps(payload), max_attempts, now, idempotency_key, now, now),
            )
        return jid

    def renew_lease(self, job_id: str) -> bool:
        now = utcnow_iso()
        lease_exp = self._lease_expiry_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE processing_jobs
                SET lease_expires_at = ?, updated_at = ?
                WHERE id = ? AND status = 'running' AND worker_id = ?
                """,
                (lease_exp, now, job_id, self.worker_id),
            )
            return cur.rowcount == 1

    def cancel_job(self, workspace_id: str, job_id: str) -> dict[str, object]:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'cancelled', worker_id = NULL, lease_expires_at = NULL, updated_at = ?
                WHERE id = ? AND workspace_id = ? AND status IN ('queued', 'running', 'dead_letter')
                """,
                (now, job_id, workspace_id),
            )
            if cur.rowcount == 0:
                raise LookupError("Job not found or already finalized")
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row)

    def replay_dead_letter(self, workspace_id: str, job_id: str) -> dict[str, object]:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'queued', attempts = 0, worker_id = NULL, lease_expires_at = NULL,
                    run_after = ?, error_message = NULL, updated_at = ?
                WHERE id = ? AND workspace_id = ? AND status IN ('dead_letter', 'failed')
                """,
                (now, now, job_id, workspace_id),
            )
            if cur.rowcount == 0:
                raise LookupError("Dead-letter job not found")
            row = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row)

    def claim_next_job(self) -> dict[str, object] | None:
        """Atomically claim one queued or expired-lease job using conditional lease update."""
        now = utcnow_iso()
        lease_exp = self._lease_expiry_iso()
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT * FROM processing_jobs
                WHERE (
                    (status = 'queued' AND run_after <= ?)
                    OR (status = 'running' AND attempts < max_attempts AND (lease_expires_at IS NULL OR lease_expires_at <= ?))
                )
                ORDER BY created_at ASC LIMIT 1
                """,
                (now, now),
            ).fetchone()
            if not row:
                return None
            cur = conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'running', worker_id = ?, lease_expires_at = ?, attempts = attempts + 1, updated_at = ?
                WHERE id = ?
                  AND (
                    (status = 'queued' AND run_after <= ?)
                    OR (status = 'running' AND attempts < max_attempts AND (lease_expires_at IS NULL OR lease_expires_at <= ?))
                  )
                """,
                (self.worker_id, lease_exp, now, row["id"], now, now),
            )
            if cur.rowcount != 1:
                return None
            claimed = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (row["id"],)).fetchone()
            return dict(claimed) if claimed else None

    async def process_one(self) -> bool:
        self.recover_interrupted_jobs()
        job = self.claim_next_job()
        if not job:
            return False

        lease_lost = False

        async def _heartbeat() -> None:
            nonlocal lease_lost
            interval = max(0.5, min(_DEFAULT_RENEW_SECONDS, self.lease_seconds / 3.0))
            while True:
                await asyncio.sleep(interval)
                if not self.renew_lease(str(job["id"])):
                    lease_lost = True
                    return

        hb_task = asyncio.create_task(_heartbeat())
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
            elif jtype == "verify_object":
                obj_id = str(payload["object_id"])
                rec, stream = await self.storage.open_object_stream(obj_id, job["workspace_id"])
                import hashlib

                digest = hashlib.sha256()
                total = 0
                async for chunk in stream:
                    digest.update(chunk)
                    total += len(chunk)
                actual_sha = digest.hexdigest()
                if str(rec["sha256"]) and actual_sha != str(rec["sha256"]):
                    raise ValueError(f"Integrity checksum mismatch for {obj_id}")
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE object_locations SET verified_at = ? WHERE object_id = ? AND version_id = ? AND status = 'active'",
                        (utcnow_iso(), obj_id, rec["current_version_id"]),
                    )
                result = {"object_id": obj_id, "sha256": actual_sha, "size_bytes": total, "verified": True}
            elif jtype == "temp_gc":
                result = await self.gc.collect_expired()
            elif jtype == "backup_create":
                result = await self.backups.create_backup(payload.get("workspace_id"))
            else:
                raise ValueError(f"Unknown job type: {jtype}")

            if lease_lost:
                logger.warning("Worker %s lost lease for job %s before commit", self.worker_id, job["id"])
                return True

            with self.db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE processing_jobs
                    SET status = 'completed', worker_id = NULL, lease_expires_at = NULL, result_json = ?, updated_at = ?
                    WHERE id = ? AND status = 'running' AND worker_id = ?
                    """,
                    (json.dumps(result), utcnow_iso(), job["id"], self.worker_id),
                )
        except Exception as exc:
            logger.exception("Worker job %s (%s) failed", job["id"], job["job_type"])
            attempts = int(job["attempts"])
            max_attempts = int(job["max_attempts"])
            if attempts >= max_attempts:
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE processing_jobs
                        SET status = 'dead_letter', worker_id = NULL, lease_expires_at = NULL, error_message = ?, updated_at = ?
                        WHERE id = ? AND status = 'running' AND worker_id = ?
                        """,
                        (str(exc)[:1000], utcnow_iso(), job["id"], self.worker_id),
                    )
            else:
                delay = min(300, (2**attempts) + random.uniform(0.1, 1.0))
                run_after = (datetime.now(timezone.utc) + timedelta(seconds=delay)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE processing_jobs
                        SET status = 'queued', worker_id = NULL, lease_expires_at = NULL, run_after = ?, error_message = ?, updated_at = ?
                        WHERE id = ? AND status = 'running' AND worker_id = ?
                        """,
                        (run_after, str(exc)[:1000], utcnow_iso(), job["id"], self.worker_id),
                    )
        finally:
            hb_task.cancel()
            try:
                await hb_task
            except asyncio.CancelledError:
                pass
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
