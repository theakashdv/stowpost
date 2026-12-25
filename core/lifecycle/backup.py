"""Backup creation and isolated restore verification with streaming SHA-256 checks."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import sqlite3
import tarfile
import tempfile
import uuid
from pathlib import Path

from core.config import StowpostConfig
from core.metadata.db import Database, utcnow_iso
from providers.factory import ProviderRegistry

logger = logging.getLogger("stowpost.lifecycle.backup")
_CHUNK = 65536


def _file_sha256_streaming(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class BackupService:
    """Creates portable verified backups and restores them into isolated STOWPOST directories."""

    def __init__(self, config: StowpostConfig, db: Database, providers: ProviderRegistry) -> None:
        self.config = config
        self.db = db
        self.providers = providers
        self.backups_root = config.backups_root
        self.backups_root.mkdir(parents=True, exist_ok=True)

    async def create_backup(self, workspace_id: str | None = None) -> dict[str, object]:
        backup_id = str(uuid.uuid4())
        now = utcnow_iso()
        archive_path = self.backups_root / f"stowpost-backup-{backup_id[:8]}.tar.gz"
        tmp_archive = self.backups_root / f".tmp-{backup_id}.tar.gz"
        tmp_db = self.backups_root / f".tmp-{backup_id}.db"

        # Online consistent SQLite snapshot using a dedicated read connection
        src_conn = sqlite3.connect(str(self.db.db_path), timeout=30.0)
        dst_conn = sqlite3.connect(str(tmp_db))
        try:
            src_conn.backup(dst_conn, pages=256)
        finally:
            dst_conn.close()
            src_conn.close()

        with self.db.read() as conn:
            if workspace_id:
                objects = conn.execute(
                    "SELECT id, workspace_id, bucket_id, object_key, current_version_id, size_bytes, sha256 FROM objects WHERE workspace_id = ? AND is_deleted = 0",
                    (workspace_id,),
                ).fetchall()
            else:
                objects = conn.execute(
                    "SELECT id, workspace_id, bucket_id, object_key, current_version_id, size_bytes, sha256 FROM objects WHERE is_deleted = 0"
                ).fetchall()

        manifest_entries: list[dict[str, object]] = []
        try:
            with tarfile.open(tmp_archive, "w:gz") as tf:
                tf.add(tmp_db, arcname="metadata/stowpost.db")

                for obj in objects:
                    with self.db.read() as conn:
                        loc = conn.execute(
                            "SELECT provider_id, physical_key, sha256, size_bytes FROM object_locations WHERE object_id = ? AND version_id = ? AND status = 'active' LIMIT 1",
                            (obj["id"], obj["current_version_id"]),
                        ).fetchone()
                    if not loc:
                        continue
                    try:
                        provider = self.providers.get_provider(loc["provider_id"], obj["workspace_id"])
                        stream = await provider.get_object(loc["physical_key"])
                        with tempfile.NamedTemporaryFile(delete=False) as stage:
                            stage_path = Path(stage.name)
                            digest = hashlib.sha256()
                            total = 0
                            async for chunk in stream:
                                stage.write(chunk)
                                digest.update(chunk)
                                total += len(chunk)
                        try:
                            actual_sha = digest.hexdigest()
                            arc_name = f"objects/{loc['physical_key']}"
                            tf.add(stage_path, arcname=arc_name)
                        finally:
                            stage_path.unlink(missing_ok=True)
                        manifest_entries.append(
                            {
                                "object_id": obj["id"],
                                "bucket_id": obj["bucket_id"],
                                "object_key": obj["object_key"],
                                "physical_key": loc["physical_key"],
                                "archive_path": arc_name,
                                "size_bytes": total,
                                "sha256": actual_sha,
                            }
                        )
                    except Exception as exc:
                        logger.warning("Backup skipped object %s: %s", obj["id"], exc)
                        manifest_entries.append(
                            {
                                "object_id": obj["id"],
                                "bucket_id": obj["bucket_id"],
                                "object_key": obj["object_key"],
                                "physical_key": loc["physical_key"],
                                "archive_path": None,
                                "size_bytes": obj["size_bytes"],
                                "sha256": obj["sha256"],
                                "skipped": True,
                                "error": str(exc),
                            }
                        )

                manifest_bytes = json.dumps(
                    {"backup_id": backup_id, "workspace_id": workspace_id, "created_at": now, "objects": manifest_entries},
                    indent=2,
                ).encode("utf-8")
                ti = tarfile.TarInfo(name="manifest.json")
                ti.size = len(manifest_bytes)
                tf.addfile(ti, io.BytesIO(manifest_bytes))

            os.replace(tmp_archive, archive_path)
        finally:
            tmp_db.unlink(missing_ok=True)
            tmp_archive.unlink(missing_ok=True)

        digest = _file_sha256_streaming(archive_path)
        size_bytes = archive_path.stat().st_size
        included_count = sum(1 for e in manifest_entries if not e.get("skipped"))

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO backups (id, workspace_id, archive_path, checksum_sha256, size_bytes, object_count, status, verified_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'created', NULL, ?)
                """,
                (backup_id, workspace_id, str(archive_path), digest, size_bytes, included_count, now),
            )

        return {
            "id": backup_id,
            "workspace_id": workspace_id,
            "archive_path": str(archive_path),
            "checksum_sha256": digest,
            "size_bytes": size_bytes,
            "object_count": included_count,
            "created_at": now,
        }

    def restore_into_isolated_dir(
        self, archive_path: Path, target_data_dir: Path, *, workspace_id: str | None = None
    ) -> dict[str, object]:
        """Extract backup into an isolated directory, verify SQLite integrity and every object's SHA-256."""
        archive_resolved = archive_path.resolve()
        if not archive_resolved.is_file():
            raise FileNotFoundError(f"Backup archive not found: {archive_resolved}")
        target_data_dir = target_data_dir.resolve()
        target_data_dir.mkdir(parents=True, exist_ok=True)
        meta_dir = target_data_dir / "metadata"
        storage_objects_dir = target_data_dir / "restored_objects"
        meta_dir.mkdir(parents=True, exist_ok=True)
        storage_objects_dir.mkdir(parents=True, exist_ok=True)

        verified_files = 0
        failed_files = 0
        details: list[dict[str, object]] = []

        with tarfile.open(archive_resolved, "r:gz") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk() or ".." in Path(member.name).parts:
                    raise ValueError(f"Unsafe member in backup archive: {member.name}")

            manifest_file = tf.extractfile("manifest.json")
            if manifest_file is None:
                raise ValueError("Backup archive missing manifest.json")
            manifest = json.loads(manifest_file.read().decode("utf-8"))
            if workspace_id and manifest.get("workspace_id") and manifest["workspace_id"] != workspace_id:
                raise PermissionError("Backup belongs to another workspace")

            db_member = tf.extractfile("metadata/stowpost.db")
            if db_member is None:
                raise ValueError("Backup archive missing metadata/stowpost.db")
            restored_db = meta_dir / "stowpost.db"
            with open(restored_db, "wb") as dfh:
                while True:
                    chunk = db_member.read(_CHUNK)
                    if not chunk:
                        break
                    dfh.write(chunk)

            check_conn = sqlite3.connect(str(restored_db))
            try:
                integrity = check_conn.execute("PRAGMA integrity_check;").fetchone()
                db_ok = bool(integrity and integrity[0] == "ok")
            finally:
                check_conn.close()
            if not db_ok:
                raise ValueError("Restored SQLite database failed integrity_check")

            for entry in manifest.get("objects", []):
                if entry.get("skipped") or not entry.get("archive_path"):
                    continue
                arc = tf.extractfile(entry["archive_path"])
                if arc is None:
                    failed_files += 1
                    details.append({"object_id": entry["object_id"], "status": "missing_in_archive"})
                    continue

                out_path = (storage_objects_dir / entry["physical_key"]).resolve()
                if storage_objects_dir not in out_path.parents:
                    raise ValueError("Restored object path escapes target directory")
                out_path.parent.mkdir(parents=True, exist_ok=True)

                digest = hashlib.sha256()
                with open(out_path, "wb") as ofh:
                    while True:
                        chunk = arc.read(_CHUNK)
                        if not chunk:
                            break
                        ofh.write(chunk)
                        digest.update(chunk)

                actual_sha = digest.hexdigest()
                if actual_sha != entry["sha256"]:
                    failed_files += 1
                    out_path.unlink(missing_ok=True)
                    details.append({"object_id": entry["object_id"], "status": "checksum_mismatch"})
                    continue

                verified_files += 1
                details.append({"object_id": entry["object_id"], "status": "verified", "sha256": actual_sha})

        status = "verified" if failed_files == 0 else "failed"
        op_id = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO restore_operations (id, backup_id, target_dir, status, verified_files, failed_files, detail_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (op_id, manifest.get("backup_id"), str(target_data_dir), status, verified_files, failed_files, json.dumps(details), now),
            )
            if manifest.get("backup_id") and failed_files == 0:
                if workspace_id:
                    conn.execute(
                        "UPDATE backups SET status = 'verified', verified_at = ? WHERE id = ? AND workspace_id = ?",
                        (now, manifest["backup_id"], workspace_id),
                    )
                else:
                    conn.execute("UPDATE backups SET status = 'verified', verified_at = ? WHERE id = ?", (now, manifest["backup_id"]))

        return {
            "restore_id": op_id,
            "status": status,
            "target_dir": str(target_data_dir),
            "restored_db": str(restored_db),
            "verified_files": verified_files,
            "failed_files": failed_files,
            "details": details,
        }
