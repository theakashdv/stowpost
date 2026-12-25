"""Workspace portability: deterministic export bundles and SHA-256 verified idempotent import."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tarfile
import tempfile
import uuid
from pathlib import Path

from core.config import StowpostConfig
from core.metadata.db import Database, utcnow_iso
from providers.factory import ProviderRegistry

_CHUNK = 65536
_MAX_MANIFEST_BYTES = 16 * 1024 * 1024
_MAX_METADATA_BYTES = 64 * 1024 * 1024
_SECRET_KEY_PATTERN = re.compile(
    r"(secret|token|password|api_?key|access_?key|credential|auth|api_hash|session_string|private_key)",
    re.IGNORECASE,
)


def _sanitize_value(value: object) -> object:
    if isinstance(value, dict):
        return _sanitize_config(value)
    if isinstance(value, list):
        return [_sanitize_value(item) for item in value]
    return value


def _sanitize_config(cfg: dict[str, object]) -> dict[str, object]:
    sanitized: dict[str, object] = {}
    for k, v in cfg.items():
        if _SECRET_KEY_PATTERN.search(str(k)):
            continue
        sanitized[k] = _sanitize_value(v)
    return sanitized


def _stream_sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


def _safe_rel_path(key: str) -> Path:
    cleaned = key.strip().lstrip("/")
    if not cleaned:
        raise ValueError("Physical key cannot be empty")
    parts = [p for p in cleaned.replace("\\", "/").split("/") if p]
    if not parts or any(p in (".", "..") or "\x00" in p for p in parts):
        raise ValueError(f"Unsafe physical key: {key!r}")
    return Path(*parts)


class PortabilityService:
    """Exports and imports workspace metadata + active local blobs with strict SHA-256 verification."""

    def __init__(self, config: StowpostConfig, db: Database, providers: ProviderRegistry) -> None:
        self.config = config
        self.db = db
        self.providers = providers

    def export_workspace(self, workspace_id: str, output_tar_path: str | Path) -> dict[str, object]:
        out_path = Path(output_tar_path).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        now = utcnow_iso()

        with self.db.read() as conn:
            ws = conn.execute("SELECT * FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
            if not ws:
                raise ValueError(f"Workspace {workspace_id} not found")

            provider_rows = conn.execute(
                """
                SELECT id, workspace_id, name, kind, storage_class_default, config_json,
                       capabilities_json, is_enabled, health_status, health_detail,
                       last_checked_at, created_at, updated_at
                FROM storage_providers
                WHERE workspace_id = ?
                ORDER BY created_at ASC
                """,
                (workspace_id,),
            ).fetchall()

            providers_data: list[dict[str, object]] = []
            local_roots: dict[str, Path] = {}
            for pr in provider_rows:
                cfg = _sanitize_config(json.loads(pr["config_json"] or "{}"))
                p_dict = dict(pr)
                p_dict["config_json"] = json.dumps(cfg)
                providers_data.append(p_dict)
                if pr["kind"] == "local" and cfg.get("root_dir"):
                    local_roots[pr["id"]] = Path(str(cfg["root_dir"])).resolve()

            projects = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM projects WHERE workspace_id = ? ORDER BY created_at ASC", (workspace_id,)
                ).fetchall()
            ]
            buckets = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM buckets WHERE workspace_id = ? ORDER BY created_at ASC", (workspace_id,)
                ).fetchall()
            ]
            objects = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM objects WHERE workspace_id = ? AND is_deleted = 0 ORDER BY created_at ASC",
                    (workspace_id,),
                ).fetchall()
            ]
            versions = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT v.* FROM object_versions v
                    JOIN objects o ON o.id = v.object_id
                    WHERE o.workspace_id = ? AND o.is_deleted = 0
                    ORDER BY v.created_at ASC
                    """,
                    (workspace_id,),
                ).fetchall()
            ]
            locations = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT l.* FROM object_locations l
                    JOIN objects o ON o.id = l.object_id
                    WHERE o.workspace_id = ? AND o.is_deleted = 0 AND l.status = 'active'
                    ORDER BY l.created_at ASC
                    """,
                    (workspace_id,),
                ).fetchall()
            ]
            collections = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT id, workspace_id, name, description, color_label, is_smart,
                           smart_query, created_at, updated_at
                    FROM collections
                    WHERE workspace_id = ?
                    ORDER BY created_at ASC
                    """,
                    (workspace_id,),
                ).fetchall()
            ]
            collection_items = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT ci.* FROM collection_items ci
                    JOIN collections c ON c.id = ci.collection_id
                    WHERE c.workspace_id = ?
                    """,
                    (workspace_id,),
                ).fetchall()
            ]
            tags = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM object_tags WHERE workspace_id = ?", (workspace_id,)
                ).fetchall()
            ]
            sites = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM sites WHERE workspace_id = ? ORDER BY created_at ASC", (workspace_id,)
                ).fetchall()
            ]
            workflows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM workflows WHERE workspace_id = ? ORDER BY created_at ASC", (workspace_id,)
                ).fetchall()
            ]
            durability_policies = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM durability_policies WHERE workspace_id = ? ORDER BY created_at ASC",
                    (workspace_id,),
                ).fetchall()
            ]
            lifecycle_rules = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT lr.* FROM lifecycle_rules lr
                    JOIN buckets b ON b.id = lr.bucket_id
                    WHERE b.workspace_id = ?
                    ORDER BY lr.created_at ASC
                    """,
                    (workspace_id,),
                ).fetchall()
            ]

        metadata_payload = {
            "format_version": "2.0",
            "exported_at": now,
            "workspace": dict(ws),
            "providers": providers_data,
            "projects": projects,
            "buckets": buckets,
            "objects": objects,
            "versions": versions,
            "locations": locations,
            "collections": collections,
            "collection_items": collection_items,
            "tags": tags,
            "sites": sites,
            "workflows": workflows,
            "durability_policies": durability_policies,
            "lifecycle_rules": lifecycle_rules,
        }
        metadata_bytes = json.dumps(metadata_payload, indent=2, sort_keys=True).encode("utf-8")
        metadata_sha256 = hashlib.sha256(metadata_bytes).hexdigest()

        tar_mode = "w" if out_path.name.endswith(".tar") else "w:gz"
        tmp_archive = out_path.parent / f".tmp-export-{uuid.uuid4().hex}"
        manifest_blobs: list[dict[str, object]] = []
        seen_blob_arc_paths: set[str] = set()

        try:
            with tarfile.open(tmp_archive, tar_mode) as tf:
                meta_ti = tarfile.TarInfo(name="metadata.json")
                meta_ti.size = len(metadata_bytes)
                tf.addfile(meta_ti, io.BytesIO(metadata_bytes))

                for loc in locations:
                    pid = str(loc["provider_id"])
                    if pid not in local_roots:
                        continue
                    objects_dir = (local_roots[pid] / "objects").resolve()
                    rel = _safe_rel_path(str(loc["physical_key"]))
                    blob_path = (objects_dir / rel).resolve()
                    if blob_path != objects_dir and objects_dir not in blob_path.parents:
                        continue
                    if not blob_path.is_file():
                        continue

                    arc_path = f"blobs/{pid}/{rel.as_posix()}"
                    if arc_path in seen_blob_arc_paths:
                        continue
                    seen_blob_arc_paths.add(arc_path)

                    blob_sha, blob_size = _stream_sha256_file(blob_path)
                    tf.add(blob_path, arcname=arc_path)
                    manifest_blobs.append(
                        {
                            "archive_path": arc_path,
                            "provider_id": pid,
                            "physical_key": rel.as_posix(),
                            "sha256": blob_sha,
                            "size_bytes": blob_size,
                        }
                    )

                manifest_payload = {
                    "format_version": "2.0",
                    "source_workspace_id": workspace_id,
                    "exported_at": now,
                    "metadata_sha256": metadata_sha256,
                    "blobs": manifest_blobs,
                }
                manifest_bytes = json.dumps(manifest_payload, indent=2, sort_keys=True).encode("utf-8")
                man_ti = tarfile.TarInfo(name="manifest.json")
                man_ti.size = len(manifest_bytes)
                tf.addfile(man_ti, io.BytesIO(manifest_bytes))

            os.replace(tmp_archive, out_path)
        finally:
            tmp_archive.unlink(missing_ok=True)

        archive_sha, archive_size = _stream_sha256_file(out_path)
        return {
            "workspace_id": workspace_id,
            "archive_path": str(out_path),
            "sha256": archive_sha,
            "size_bytes": archive_size,
            "metadata_sha256": metadata_sha256,
            "object_count": len(objects),
            "blob_count": len(manifest_blobs),
            "counts": {
                "providers": len(providers_data),
                "projects": len(projects),
                "buckets": len(buckets),
                "objects": len(objects),
                "versions": len(versions),
                "collections": len(collections),
                "tags": len(tags),
                "sites": len(sites),
                "workflows": len(workflows),
                "durability_policies": len(durability_policies),
                "blobs": len(manifest_blobs),
            },
        }

    @staticmethod
    def _unused_id(conn, table: str, preferred_id: str) -> str:
        row = conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (preferred_id,)).fetchone()
        return preferred_id if row is None else str(uuid.uuid4())

    def import_workspace(self, target_workspace_id: str, archive_path: str | Path) -> dict[str, object]:
        arc_resolved = Path(archive_path).resolve()
        if not arc_resolved.is_file():
            raise FileNotFoundError(f"Export archive not found: {arc_resolved}")

        with self.db.read() as conn:
            ws = conn.execute("SELECT id FROM workspaces WHERE id = ?", (target_workspace_id,)).fetchone()
            if not ws:
                raise ValueError(f"Target workspace {target_workspace_id} not found")

        with tempfile.TemporaryDirectory(prefix="stowpost-import-") as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            verified_blobs: dict[tuple[str, str], Path] = {}

            with tarfile.open(arc_resolved, "r:*") as tf:
                for member in tf.getmembers():
                    if member.issym() or member.islnk():
                        raise ValueError(f"Unsafe link member in archive: {member.name}")
                    member_path = Path(member.name)
                    if member_path.is_absolute() or ".." in member_path.parts:
                        raise ValueError(f"Unsafe path traversal member in archive: {member.name}")

                man_member = tf.getmember("manifest.json")
                if not man_member.isfile() or man_member.size > _MAX_MANIFEST_BYTES:
                    raise ValueError("Invalid or oversized manifest.json in archive")
                man_fh = tf.extractfile(man_member)
                if man_fh is None:
                    raise ValueError("Export archive missing manifest.json")
                man_raw = man_fh.read(_MAX_MANIFEST_BYTES + 1)
                if len(man_raw) > _MAX_MANIFEST_BYTES:
                    raise ValueError("manifest.json exceeds maximum permitted size")
                manifest = json.loads(man_raw.decode("utf-8"))

                meta_member = tf.getmember("metadata.json")
                if not meta_member.isfile() or meta_member.size > _MAX_METADATA_BYTES:
                    raise ValueError("Invalid or oversized metadata.json in archive")
                meta_fh = tf.extractfile(meta_member)
                if meta_fh is None:
                    raise ValueError("Export archive missing metadata.json")
                meta_bytes = meta_fh.read(_MAX_METADATA_BYTES + 1)
                if len(meta_bytes) > _MAX_METADATA_BYTES:
                    raise ValueError("metadata.json exceeds maximum permitted size")
                expected_meta_sha = manifest.get("metadata_sha256")
                actual_meta_sha = hashlib.sha256(meta_bytes).hexdigest()
                if expected_meta_sha and actual_meta_sha != expected_meta_sha:
                    raise ValueError("metadata.json SHA-256 verification failed")
                metadata = json.loads(meta_bytes.decode("utf-8"))

                max_total_extract = min(max(self.config.max_upload_bytes * 4, 256 * 1024 * 1024), 2 * 1024**3)
                total_extracted = len(man_raw) + len(meta_bytes)

                # Verify every blob SHA-256 before writing anything to target workspace
                for idx, blob_entry in enumerate(manifest.get("blobs", [])):
                    arc_name = str(blob_entry["archive_path"])
                    expected_sha = str(blob_entry["sha256"]).lower()
                    expected_size = int(blob_entry["size_bytes"])
                    blob_member = tf.getmember(arc_name)
                    if not blob_member.isfile():
                        raise ValueError(f"Blob archive entry is not a regular file: {arc_name}")
                    bfh = tf.extractfile(blob_member)
                    if bfh is None:
                        raise ValueError(f"Missing blob in archive: {arc_name}")

                    staged_file = tmp_dir / f"blob-{idx}.bin"
                    digest = hashlib.sha256()
                    total = 0
                    with open(staged_file, "wb") as out:
                        while True:
                            chunk = bfh.read(_CHUNK)
                            if not chunk:
                                break
                            total += len(chunk)
                            total_extracted += len(chunk)
                            if total_extracted > max_total_extract:
                                raise ValueError("Import archive exceeds maximum permitted uncompressed size")
                            out.write(chunk)
                            digest.update(chunk)

                    actual_sha = digest.hexdigest().lower()
                    if actual_sha != expected_sha or total != expected_size:
                        raise ValueError(
                            f"Blob SHA-256 verification failed for {arc_name}: "
                            f"expected {expected_sha} ({expected_size}B), got {actual_sha} ({total}B)"
                        )
                    verified_blobs[(str(blob_entry["provider_id"]), str(blob_entry["physical_key"]))] = staged_file

            now = utcnow_iso()
            counts = {
                "providers_imported": 0,
                "projects_imported": 0,
                "buckets_imported": 0,
                "objects_imported": 0,
                "collections_imported": 0,
                "tags_imported": 0,
                "sites_imported": 0,
                "workflows_imported": 0,
                "durability_policies_imported": 0,
                "skipped_duplicates": 0,
                "verified_blobs": len(verified_blobs),
            }

            provider_id_map: dict[str, str] = {}
            local_target_roots: dict[str, Path] = {}
            project_id_map: dict[str, str] = {}
            bucket_id_map: dict[str, str] = {}
            object_id_map: dict[str, str] = {}
            version_id_map: dict[str, str] = {}

            with self.db.transaction() as conn:
                # 1. Providers
                for prov in metadata.get("providers", []):
                    old_pid = str(prov["id"])
                    by_id = conn.execute(
                        "SELECT id, kind, config_json FROM storage_providers WHERE id = ? AND workspace_id = ?",
                        (old_pid, target_workspace_id),
                    ).fetchone()
                    if by_id:
                        provider_id_map[old_pid] = by_id["id"]
                        if by_id["kind"] == "local":
                            cfg = json.loads(by_id["config_json"] or "{}")
                            if cfg.get("root_dir"):
                                local_target_roots[by_id["id"]] = Path(str(cfg["root_dir"])).resolve()
                        continue

                    by_name = conn.execute(
                        "SELECT id, kind, config_json FROM storage_providers WHERE workspace_id = ? AND name = ?",
                        (target_workspace_id, prov["name"]),
                    ).fetchone()
                    if by_name:
                        provider_id_map[old_pid] = by_name["id"]
                        if by_name["kind"] == "local":
                            cfg = json.loads(by_name["config_json"] or "{}")
                            if cfg.get("root_dir"):
                                local_target_roots[by_name["id"]] = Path(str(cfg["root_dir"])).resolve()
                        continue

                    new_pid = self._unused_id(conn, "storage_providers", old_pid)
                    cfg = _sanitize_config(json.loads(prov.get("config_json") or "{}"))
                    is_enabled = int(prov.get("is_enabled", 1))
                    if prov["kind"] == "local":
                        root_dir = (self.config.storage_root / target_workspace_id / f"imported-{new_pid[:8]}").resolve()
                        (root_dir / "objects").mkdir(parents=True, exist_ok=True)
                        cfg["root_dir"] = str(root_dir)
                        local_target_roots[new_pid] = root_dir
                    else:
                        # Non-local providers cannot operate without unexported secrets
                        is_enabled = 0

                    conn.execute(
                        """
                        INSERT INTO storage_providers
                        (id, workspace_id, name, kind, storage_class_default, config_json, encrypted_secrets,
                         capabilities_json, is_enabled, health_status, health_detail, last_checked_at, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_pid,
                            target_workspace_id,
                            prov["name"],
                            prov["kind"],
                            prov.get("storage_class_default", "WARM"),
                            json.dumps(cfg),
                            prov.get("capabilities_json", "{}"),
                            is_enabled,
                            prov.get("health_status", "unknown"),
                            prov.get("health_detail"),
                            prov.get("last_checked_at"),
                            prov.get("created_at", now),
                            now,
                        ),
                    )
                    provider_id_map[old_pid] = new_pid
                    counts["providers_imported"] += 1

                # Fallback default local provider in target workspace if needed
                fallback_prov = conn.execute(
                    "SELECT id, kind, config_json FROM storage_providers WHERE workspace_id = ? AND is_enabled = 1 ORDER BY created_at ASC LIMIT 1",
                    (target_workspace_id,),
                ).fetchone()
                fallback_pid = fallback_prov["id"] if fallback_prov else None

                # Materialize verified blobs onto target local storage roots
                for (old_pid, phys_key), staged_path in verified_blobs.items():
                    mapped_pid = provider_id_map.get(old_pid)
                    if not mapped_pid or mapped_pid not in local_target_roots:
                        continue
                    objects_dir = (local_target_roots[mapped_pid] / "objects").resolve()
                    rel = _safe_rel_path(phys_key)
                    dst = (objects_dir / rel).resolve()
                    if dst != objects_dir and objects_dir not in dst.parents:
                        raise ValueError("Blob target path escapes provider root")
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if not dst.exists():
                        tmp_dst = dst.parent / f".tmp-import-{uuid.uuid4().hex}"
                        try:
                            with open(staged_path, "rb") as src_fh, open(tmp_dst, "wb") as dst_fh:
                                while True:
                                    chunk = src_fh.read(_CHUNK)
                                    if not chunk:
                                        break
                                    dst_fh.write(chunk)
                                dst_fh.flush()
                                os.fsync(dst_fh.fileno())
                            os.replace(tmp_dst, dst)
                        finally:
                            tmp_dst.unlink(missing_ok=True)

                # 2. Projects
                for proj in metadata.get("projects", []):
                    old_proj_id = str(proj["id"])
                    existing = conn.execute(
                        "SELECT id FROM projects WHERE workspace_id = ? AND slug = ?",
                        (target_workspace_id, proj["slug"]),
                    ).fetchone()
                    if existing:
                        project_id_map[old_proj_id] = existing["id"]
                        counts["skipped_duplicates"] += 1
                        continue
                    new_proj_id = self._unused_id(conn, "projects", old_proj_id)
                    conn.execute(
                        """
                        INSERT INTO projects (id, workspace_id, slug, name, description, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_proj_id,
                            target_workspace_id,
                            proj["slug"],
                            proj["name"],
                            proj.get("description", ""),
                            proj.get("created_at", now),
                            now,
                        ),
                    )
                    project_id_map[old_proj_id] = new_proj_id
                    counts["projects_imported"] += 1

                # 3. Buckets
                for bucket in metadata.get("buckets", []):
                    old_bid = str(bucket["id"])
                    existing = conn.execute(
                        "SELECT id FROM buckets WHERE workspace_id = ? AND name = ?",
                        (target_workspace_id, bucket["name"]),
                    ).fetchone()
                    if existing:
                        bucket_id_map[old_bid] = existing["id"]
                        counts["skipped_duplicates"] += 1
                        continue
                    mapped_proj = project_id_map.get(str(bucket["project_id"]))
                    mapped_prov = provider_id_map.get(str(bucket["default_provider_id"]), fallback_pid)
                    if not mapped_proj or not mapped_prov:
                        continue
                    new_bid = self._unused_id(conn, "buckets", old_bid)
                    conn.execute(
                        """
                        INSERT INTO buckets
                        (id, workspace_id, project_id, name, visibility, storage_class, default_provider_id,
                         versioning_enabled, quota_bytes, lifecycle_days, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_bid,
                            target_workspace_id,
                            mapped_proj,
                            bucket["name"],
                            bucket.get("visibility", "private"),
                            bucket.get("storage_class", "WARM"),
                            mapped_prov,
                            int(bucket.get("versioning_enabled", 1)),
                            bucket.get("quota_bytes"),
                            bucket.get("lifecycle_days"),
                            bucket.get("created_at", now),
                            now,
                        ),
                    )
                    bucket_id_map[old_bid] = new_bid
                    counts["buckets_imported"] += 1

                # Index versions & locations by original object_id
                versions_by_obj: dict[str, list[dict[str, object]]] = {}
                for ver in metadata.get("versions", []):
                    versions_by_obj.setdefault(str(ver["object_id"]), []).append(ver)

                locations_by_obj: dict[str, list[dict[str, object]]] = {}
                for loc in metadata.get("locations", []):
                    locations_by_obj.setdefault(str(loc["object_id"]), []).append(loc)

                # 4. Objects, Versions, Locations & Content Blobs
                added_bytes = 0
                for obj in metadata.get("objects", []):
                    old_oid = str(obj["id"])
                    mapped_bid = bucket_id_map.get(str(obj["bucket_id"]))
                    mapped_proj = project_id_map.get(str(obj["project_id"]))
                    if not mapped_bid or not mapped_proj:
                        continue

                    existing = conn.execute(
                        "SELECT id FROM objects WHERE bucket_id = ? AND object_key = ?",
                        (mapped_bid, obj["object_key"]),
                    ).fetchone()
                    if existing:
                        object_id_map[old_oid] = existing["id"]
                        counts["skipped_duplicates"] += 1
                        continue

                    new_oid = self._unused_id(conn, "objects", old_oid)
                    object_id_map[old_oid] = new_oid

                    obj_versions = versions_by_obj.get(old_oid, [])
                    for ver in obj_versions:
                        old_vid = str(ver["id"])
                        new_vid = self._unused_id(conn, "object_versions", old_vid)
                        version_id_map[old_vid] = new_vid

                    mapped_current_vid = (
                        version_id_map.get(str(obj["current_version_id"]))
                        if obj.get("current_version_id")
                        else None
                    )

                    conn.execute(
                        """
                        INSERT INTO objects
                        (id, workspace_id, project_id, bucket_id, object_key, current_version_id, mime_type,
                         size_bytes, sha256, etag, storage_class, availability_state, metadata_json,
                         is_deleted, deleted_at, expires_at, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, ?)
                        """,
                        (
                            new_oid,
                            target_workspace_id,
                            mapped_proj,
                            mapped_bid,
                            obj["object_key"],
                            mapped_current_vid,
                            obj["mime_type"],
                            int(obj["size_bytes"]),
                            obj.get("sha256", ""),
                            obj.get("etag", ""),
                            obj.get("storage_class", "WARM"),
                            obj.get("availability_state", "available"),
                            obj.get("metadata_json", "{}"),
                            obj.get("expires_at"),
                            obj.get("created_at", now),
                            now,
                        ),
                    )
                    conn.execute(
                        "INSERT INTO objects_fts (object_id, bucket_id, object_key, mime_type) VALUES (?, ?, ?, ?)",
                        (new_oid, mapped_bid, obj["object_key"], obj["mime_type"]),
                    )
                    added_bytes += int(obj["size_bytes"])
                    counts["objects_imported"] += 1

                    for ver in obj_versions:
                        new_vid = version_id_map[str(ver["id"])]
                        conn.execute(
                            """
                            INSERT INTO object_versions
                            (id, object_id, version_number, size_bytes, sha256, etag, mime_type, is_current, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_vid,
                                new_oid,
                                int(ver["version_number"]),
                                int(ver["size_bytes"]),
                                ver.get("sha256", ""),
                                ver.get("etag", ""),
                                ver["mime_type"],
                                int(ver.get("is_current", 1)),
                                ver.get("created_at", now),
                            ),
                        )

                    for loc in locations_by_obj.get(old_oid, []):
                        mapped_vid = version_id_map.get(str(loc["version_id"]))
                        mapped_pid = provider_id_map.get(str(loc["provider_id"]))
                        if not mapped_vid or not mapped_pid:
                            continue
                        phys_key = str(loc["physical_key"])
                        if loc.get("sha256") and int(loc["size_bytes"]) > 0:
                            existing_blob = conn.execute(
                                "SELECT id, physical_key FROM content_blobs WHERE workspace_id = ? AND provider_id = ? AND sha256 = ?",
                                (target_workspace_id, mapped_pid, loc["sha256"]),
                            ).fetchone()
                            if existing_blob:
                                phys_key = existing_blob["physical_key"]
                                conn.execute(
                                    "UPDATE content_blobs SET ref_count = ref_count + 1 WHERE id = ?",
                                    (existing_blob["id"],),
                                )
                            else:
                                conn.execute(
                                    """
                                    INSERT INTO content_blobs
                                    (id, workspace_id, provider_id, sha256, physical_key, size_bytes, ref_count, created_at)
                                    VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                                    """,
                                    (
                                        str(uuid.uuid4()),
                                        target_workspace_id,
                                        mapped_pid,
                                        loc["sha256"],
                                        phys_key,
                                        int(loc["size_bytes"]),
                                        now,
                                    ),
                                )
                        new_loc_id = self._unused_id(conn, "object_locations", str(loc["id"]))
                        conn.execute(
                            """
                            INSERT INTO object_locations
                            (id, object_id, version_id, provider_id, physical_key, replica_role, status,
                             size_bytes, sha256, verified_at, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_loc_id,
                                new_oid,
                                mapped_vid,
                                mapped_pid,
                                phys_key,
                                loc.get("replica_role", "primary"),
                                loc.get("status", "active"),
                                int(loc["size_bytes"]),
                                loc.get("sha256", ""),
                                loc.get("verified_at"),
                                loc.get("created_at", now),
                            ),
                        )

                if added_bytes > 0:
                    conn.execute(
                        "UPDATE workspaces SET used_bytes = used_bytes + ?, updated_at = ? WHERE id = ?",
                        (added_bytes, now, target_workspace_id),
                    )

                # 5. Collections & Items
                collection_id_map: dict[str, str] = {}
                for col in metadata.get("collections", []):
                    old_cid = str(col["id"])
                    existing = conn.execute(
                        "SELECT id FROM collections WHERE workspace_id = ? AND name = ?",
                        (target_workspace_id, col["name"]),
                    ).fetchone()
                    if existing:
                        collection_id_map[old_cid] = existing["id"]
                        continue
                    new_cid = self._unused_id(conn, "collections", old_cid)
                    conn.execute(
                        """
                        INSERT INTO collections
                        (id, workspace_id, name, description, color_label, is_smart, smart_query,
                         share_token_hash, share_expires_at, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                        """,
                        (
                            new_cid,
                            target_workspace_id,
                            col["name"],
                            col.get("description", ""),
                            col.get("color_label", "cobalt"),
                            int(col.get("is_smart", 0)),
                            col.get("smart_query"),
                            col.get("created_at", now),
                            now,
                        ),
                    )
                    collection_id_map[old_cid] = new_cid
                    counts["collections_imported"] += 1

                for ci in metadata.get("collection_items", []):
                    mapped_cid = collection_id_map.get(str(ci["collection_id"]))
                    mapped_oid = object_id_map.get(str(ci["object_id"]))
                    if mapped_cid and mapped_oid:
                        conn.execute(
                            "INSERT OR IGNORE INTO collection_items (collection_id, object_id, added_at) VALUES (?, ?, ?)",
                            (mapped_cid, mapped_oid, ci.get("added_at", now)),
                        )

                # 6. Tags
                for tag in metadata.get("tags", []):
                    mapped_oid = object_id_map.get(str(tag["object_id"]))
                    if not mapped_oid:
                        continue
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO object_tags (workspace_id, object_id, tag, color, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (target_workspace_id, mapped_oid, tag["tag"], tag.get("color", "slate"), tag.get("created_at", now)),
                    )
                    counts["tags_imported"] += cur.rowcount

                # 7. Sites
                for site in metadata.get("sites", []):
                    mapped_proj = project_id_map.get(str(site["project_id"]))
                    if not mapped_proj:
                        continue
                    existing_ws_site = conn.execute(
                        "SELECT id FROM sites WHERE workspace_id = ? AND slug = ?",
                        (target_workspace_id, site["slug"]),
                    ).fetchone()
                    if existing_ws_site:
                        continue
                    slug_taken = conn.execute("SELECT id FROM sites WHERE slug = ?", (site["slug"],)).fetchone()
                    site_slug = f"{site['slug']}-{target_workspace_id[:6]}" if slug_taken else site["slug"]
                    new_sid = self._unused_id(conn, "sites", str(site["id"]))
                    conn.execute(
                        """
                        INSERT INTO sites
                        (id, workspace_id, project_id, slug, name, spa_fallback, not_found_page,
                         headers_json, redirects_json, active_deployment_id, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                        """,
                        (
                            new_sid,
                            target_workspace_id,
                            mapped_proj,
                            site_slug,
                            site["name"],
                            int(site.get("spa_fallback", 1)),
                            site.get("not_found_page", "404.html"),
                            site.get("headers_json", "{}"),
                            site.get("redirects_json", "[]"),
                            site.get("created_at", now),
                            now,
                        ),
                    )
                    counts["sites_imported"] += 1

                # 8. Workflows
                for wf in metadata.get("workflows", []):
                    existing_wf = conn.execute(
                        "SELECT id FROM workflows WHERE workspace_id = ? AND name = ?",
                        (target_workspace_id, wf["name"]),
                    ).fetchone()
                    if existing_wf:
                        continue
                    new_wf_id = self._unused_id(conn, "workflows", str(wf["id"]))
                    conn.execute(
                        """
                        INSERT INTO workflows
                        (id, workspace_id, name, event_type, bucket_filter, conditions_json, actions_json,
                         is_enabled, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_wf_id,
                            target_workspace_id,
                            wf["name"],
                            wf["event_type"],
                            wf.get("bucket_filter"),
                            wf.get("conditions_json", "{}"),
                            wf.get("actions_json", "[]"),
                            int(wf.get("is_enabled", 1)),
                            wf.get("created_at", now),
                            now,
                        ),
                    )
                    counts["workflows_imported"] += 1

                # 9. Durability Policies
                for dp in metadata.get("durability_policies", []):
                    mapped_bid = bucket_id_map.get(str(dp["bucket_id"]))
                    if not mapped_bid:
                        continue
                    existing_dp = conn.execute(
                        "SELECT id FROM durability_policies WHERE bucket_id = ?",
                        (mapped_bid,),
                    ).fetchone()
                    if existing_dp:
                        continue
                    new_dp_id = self._unused_id(conn, "durability_policies", str(dp["id"]))
                    conn.execute(
                        """
                        INSERT INTO durability_policies
                        (id, workspace_id, bucket_id, profile, min_replicas, trash_retention_days, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_dp_id,
                            target_workspace_id,
                            mapped_bid,
                            dp.get("profile", "SINGLE_COPY"),
                            int(dp.get("min_replicas", 1)),
                            int(dp.get("trash_retention_days", 30)),
                            dp.get("created_at", now),
                        ),
                    )
                    counts["durability_policies_imported"] += 1

                # 10. Lifecycle Rules
                for lr in metadata.get("lifecycle_rules", []):
                    mapped_bid = bucket_id_map.get(str(lr["bucket_id"]))
                    if not mapped_bid:
                        continue
                    existing_lr = conn.execute(
                        """
                        SELECT id FROM lifecycle_rules
                        WHERE bucket_id = ? AND prefix = ?
                              AND expire_days IS ? AND transition_class IS ?
                        """,
                        (mapped_bid, lr.get("prefix", ""), lr.get("expire_days"), lr.get("transition_class")),
                    ).fetchone()
                    if existing_lr:
                        continue
                    new_lr_id = self._unused_id(conn, "lifecycle_rules", str(lr["id"]))
                    conn.execute(
                        """
                        INSERT INTO lifecycle_rules
                        (id, bucket_id, prefix, expire_days, transition_class, is_enabled, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_lr_id,
                            mapped_bid,
                            lr.get("prefix", ""),
                            lr.get("expire_days"),
                            lr.get("transition_class"),
                            int(lr.get("is_enabled", 1)),
                            lr.get("created_at", now),
                        ),
                    )

        return {
            "status": "imported",
            "target_workspace_id": target_workspace_id,
            "source_workspace_id": manifest.get("source_workspace_id"),
            "imported_objects": counts["objects_imported"],
            **counts,
        }
