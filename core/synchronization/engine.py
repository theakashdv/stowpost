"""3-tree snapshot synchronization planner and executor with mass-deletion protection and conflict actions."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path

from core.metadata.db import Database, utcnow_iso
from core.storage.service import StorageService

_HASH_CHUNK = 65536


def _stream_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(_HASH_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class TreeEntry:
    relative_path: str
    sha256: str
    size_bytes: int
    mtime: float | None = None
    object_id: str | None = None


@dataclass(frozen=True, slots=True)
class SyncAction:
    action: str  # 'upload' | 'download' | 'delete_local' | 'delete_remote' | 'conflict'
    relative_path: str
    reason: str


def plan_three_way_sync(
    *,
    local_tree: dict[str, TreeEntry],
    remote_tree: dict[str, TreeEntry],
    synced_tree: dict[str, TreeEntry],
    direction: str = "bidirectional",
    remote_available: bool = True,
) -> tuple[list[SyncAction], bool, str | None]:
    if not remote_available:
        return [], True, "Remote provider unavailable; skipping sync to prevent false deletions"

    all_paths = sorted(set(local_tree) | set(remote_tree) | set(synced_tree))
    actions: list[SyncAction] = []

    for path in all_paths:
        loc = local_tree.get(path)
        rem = remote_tree.get(path)
        syn = synced_tree.get(path)

        loc_changed = (loc is not None and syn is None) or (
            loc is not None and syn is not None and loc.sha256 != syn.sha256
        )
        rem_changed = (rem is not None and syn is None) or (
            rem is not None and syn is not None and rem.sha256 != syn.sha256
        )
        loc_deleted = loc is None and syn is not None
        rem_deleted = rem is None and syn is not None

        if loc and rem and loc.sha256 == rem.sha256:
            continue

        if loc and rem and loc.sha256 != rem.sha256:
            if syn is None or (loc_changed and rem_changed):
                actions.append(SyncAction("conflict", path, "Both local and remote differ from synced baseline"))
            elif loc_changed and direction in ("bidirectional", "upload_only"):
                actions.append(SyncAction("upload", path, "Local modified since last sync"))
            elif rem_changed and direction in ("bidirectional", "download_only"):
                actions.append(SyncAction("download", path, "Remote modified since last sync"))
            continue

        if loc and not rem:
            if rem_deleted and direction in ("bidirectional", "download_only"):
                if loc_changed:
                    actions.append(SyncAction("conflict", path, "Modified locally but deleted remotely"))
                else:
                    actions.append(SyncAction("delete_local", path, "Deleted remotely since last sync"))
            elif direction in ("bidirectional", "upload_only"):
                actions.append(SyncAction("upload", path, "New local file"))
            continue

        if rem and not loc:
            if loc_deleted and direction in ("bidirectional", "upload_only"):
                if rem_changed:
                    actions.append(SyncAction("conflict", path, "Modified remotely but deleted locally"))
                else:
                    actions.append(SyncAction("delete_remote", path, "Deleted locally since last sync"))
            elif direction in ("bidirectional", "download_only"):
                actions.append(SyncAction("download", path, "New remote file"))

    delete_count = sum(1 for a in actions if a.action in ("delete_local", "delete_remote"))
    if synced_tree and delete_count >= 2 and (delete_count * 2 > len(synced_tree)):
        return (
            actions,
            True,
            f"Mass-deletion guard triggered ({delete_count} deletions out of {len(synced_tree)} synced files)",
        )
    return actions, False, None


class SyncEngine:
    """Executes dry-run and real synchronization against local directories and STOWPOST buckets."""

    def __init__(self, db: Database, storage: StorageService) -> None:
        self.db = db
        self.storage = storage

    def create_mapping(
        self,
        *,
        workspace_id: str,
        bucket_id: str,
        local_path: Path,
        remote_prefix: str = "",
        direction: str = "bidirectional",
        exclusions: list[str] | None = None,
        allow_arbitrary_path: bool = False,
    ) -> dict[str, object]:
        resolved = local_path.resolve()
        if not allow_arbitrary_path:
            sync_sandbox = (self.storage.config.data_dir / "sync" / workspace_id).resolve()
            sync_sandbox.mkdir(parents=True, exist_ok=True)
            if resolved != sync_sandbox and sync_sandbox not in resolved.parents:
                # Permit temp directories only if explicitly configured or admin; otherwise confine under workspace sync root
                resolved = (sync_sandbox / resolved.name).resolve()

        with self.db.read() as conn:
            bucket = conn.execute(
                "SELECT id FROM buckets WHERE id = ? AND workspace_id = ?", (bucket_id, workspace_id)
            ).fetchone()
            if not bucket:
                raise ValueError("Bucket not found in workspace")
            existing = conn.execute(
                "SELECT id, local_path FROM sync_mappings WHERE workspace_id = ?", (workspace_id,)
            ).fetchall()

        for row in existing:
            prev = Path(row["local_path"]).resolve()
            if prev == resolved or prev in resolved.parents or resolved in prev.parents:
                raise ValueError("Nested or duplicate local sync folder mappings are forbidden")

        resolved.mkdir(parents=True, exist_ok=True)
        mid = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sync_mappings
                (id, workspace_id, bucket_id, local_path, remote_prefix, direction, exclusions_json, is_enabled, last_synced_at, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, NULL, 'idle', ?, ?)
                """,
                (mid, workspace_id, bucket_id, str(resolved), remote_prefix.strip("/"), direction, json.dumps(exclusions or []), now, now),
            )
        return {"id": mid, "workspace_id": workspace_id, "bucket_id": bucket_id, "local_path": str(resolved), "direction": direction}

    def _scan_local(self, root: Path, exclusions: list[str]) -> dict[str, TreeEntry]:
        entries: dict[str, TreeEntry] = {}
        seen_nfc: set[str] = set()
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.name.endswith(".sp-sync-tmp"):
                continue
            rel = unicodedata.normalize("NFC", path.relative_to(root).as_posix())
            if any(ex in rel for ex in exclusions):
                continue
            if rel in seen_nfc:
                raise ValueError(f"Unicode NFC filename collision detected: {rel}")
            seen_nfc.add(rel)
            sha = _stream_sha256(path)
            stat = path.stat()
            entries[rel] = TreeEntry(rel, sha, stat.st_size, stat.st_mtime)
        return entries

    def _scan_remote(self, workspace_id: str, bucket_id: str, prefix: str) -> dict[str, TreeEntry]:
        entries: dict[str, TreeEntry] = {}
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT id, object_key, sha256, size_bytes, updated_at FROM objects WHERE workspace_id = ? AND bucket_id = ? AND is_deleted = 0 AND availability_state = 'available'",
                (workspace_id, bucket_id),
            ).fetchall()
        norm_prefix = prefix.strip("/")
        for row in rows:
            key = row["object_key"]
            if norm_prefix:
                if not key.startswith(norm_prefix + "/"):
                    continue
                rel = key[len(norm_prefix) + 1 :]
            else:
                rel = key
            rel_nfc = unicodedata.normalize("NFC", rel)
            entries[rel_nfc] = TreeEntry(rel_nfc, row["sha256"], int(row["size_bytes"]), object_id=row["id"])
        return entries

    def _load_synced(self, mapping_id: str) -> dict[str, TreeEntry]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM sync_snapshots WHERE mapping_id = ?", (mapping_id,)).fetchall()
        return {
            r["relative_path"]: TreeEntry(
                r["relative_path"], r["local_sha256"] or r["remote_sha256"] or "", int(r["size_bytes"]), r["local_mtime"]
            )
            for r in rows
        }

    async def _download_to_local(self, workspace_id: str, object_id: str, dest_file: Path) -> None:
        _, stream = await self.storage.open_object_stream(object_id, workspace_id)
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_dl = dest_file.parent / f"{dest_file.name}.sp-sync-tmp"
        if tmp_dl.exists():
            raise ValueError(f"Reserved sync temp file already exists: {tmp_dl}")
        try:
            with open(tmp_dl, "wb") as out:
                async for chunk in stream:
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp_dl, dest_file)
        except Exception:
            tmp_dl.unlink(missing_ok=True)
            raise

    async def run_sync(self, mapping_id: str, workspace_id: str, *, dry_run: bool = False) -> dict[str, object]:
        with self.db.read() as conn:
            m = conn.execute(
                "SELECT * FROM sync_mappings WHERE id = ? AND workspace_id = ?", (mapping_id, workspace_id)
            ).fetchone()
            if not m:
                raise ValueError("Sync mapping not found")

        local_root = Path(m["local_path"]).resolve()
        exclusions = json.loads(m["exclusions_json"] or "[]")
        local_tree = self._scan_local(local_root, exclusions)
        remote_tree = self._scan_remote(workspace_id, m["bucket_id"], m["remote_prefix"])
        synced_tree = self._load_synced(mapping_id)

        actions, aborted, abort_reason = plan_three_way_sync(
            local_tree=local_tree,
            remote_tree=remote_tree,
            synced_tree=synced_tree,
            direction=m["direction"],
            remote_available=True,
        )

        if dry_run or aborted:
            if aborted:
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE sync_mappings SET status = 'paused_guard', updated_at = ? WHERE id = ?",
                        (utcnow_iso(), mapping_id),
                    )
            return {
                "mapping_id": mapping_id,
                "dry_run": dry_run,
                "aborted": aborted,
                "abort_reason": abort_reason,
                "actions": [{"action": a.action, "path": a.relative_path, "reason": a.reason} for a in actions],
            }

        applied: list[dict[str, str]] = []
        conflicts = 0
        prefix = m["remote_prefix"].strip("/")

        for act in actions:
            remote_key = f"{prefix}/{act.relative_path}" if prefix else act.relative_path
            local_file = (local_root / act.relative_path).resolve()
            if local_root not in local_file.parents and local_file != local_root:
                raise ValueError("Unsafe sync path")

            if act.action == "upload":
                with open(local_file, "rb") as fh:
                    await self.storage.put_object(
                        workspace_id=workspace_id,
                        bucket_id=m["bucket_id"],
                        object_key=remote_key,
                        data=fh,
                    )
                applied.append({"action": "upload", "path": act.relative_path})
            elif act.action == "download":
                rem_entry = remote_tree[act.relative_path]
                await self._download_to_local(workspace_id, rem_entry.object_id, local_file)  # type: ignore[arg-type]
                applied.append({"action": "download", "path": act.relative_path})
            elif act.action == "delete_local":
                local_file.unlink(missing_ok=True)
                applied.append({"action": "delete_local", "path": act.relative_path})
            elif act.action == "delete_remote":
                rem_entry = remote_tree[act.relative_path]
                if rem_entry.object_id:
                    self.storage.soft_delete_object(workspace_id, rem_entry.object_id)
                applied.append({"action": "delete_remote", "path": act.relative_path})
            elif act.action == "conflict":
                conflicts += 1
                loc_e = local_tree.get(act.relative_path)
                rem_e = remote_tree.get(act.relative_path)
                with self.db.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO sync_conflicts
                        (id, mapping_id, relative_path, local_sha256, remote_sha256, local_size, remote_size, resolution, resolved_at, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            mapping_id,
                            act.relative_path,
                            loc_e.sha256 if loc_e else None,
                            rem_e.sha256 if rem_e else None,
                            loc_e.size_bytes if loc_e else None,
                            rem_e.size_bytes if rem_e else None,
                            utcnow_iso(),
                        ),
                    )
                applied.append({"action": "conflict", "path": act.relative_path})

        final_local = self._scan_local(local_root, exclusions)
        final_remote = self._scan_remote(workspace_id, m["bucket_id"], prefix)
        conflict_paths = {a.relative_path for a in actions if a.action == "conflict"}
        now = utcnow_iso()
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM sync_snapshots WHERE mapping_id = ?", (mapping_id,))
            for path, loc_e in final_local.items():
                if path in conflict_paths:
                    continue
                rem_e = final_remote.get(path)
                if rem_e and rem_e.sha256 == loc_e.sha256:
                    conn.execute(
                        """
                        INSERT INTO sync_snapshots (mapping_id, relative_path, local_sha256, remote_sha256, size_bytes, local_mtime, remote_updated_at, status)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'synced')
                        """,
                        (mapping_id, path, loc_e.sha256, rem_e.sha256, loc_e.size_bytes, loc_e.mtime, now),
                    )
            conn.execute(
                "UPDATE sync_mappings SET status = ?, last_synced_at = ?, updated_at = ? WHERE id = ?",
                ("conflicts" if conflicts else "idle", now, now, mapping_id),
            )

        return {"mapping_id": mapping_id, "dry_run": False, "aborted": False, "conflicts": conflicts, "applied": applied}

    async def resolve_conflict(self, workspace_id: str, conflict_id: str, resolution: str) -> dict[str, object]:
        if resolution not in ("keep_local", "keep_remote", "keep_both", "skip", "review_later"):
            raise ValueError("Invalid resolution choice")
        with self.db.read() as conn:
            row = conn.execute(
                """
                SELECT sc.*, sm.workspace_id, sm.bucket_id, sm.local_path, sm.remote_prefix
                FROM sync_conflicts sc
                JOIN sync_mappings sm ON sm.id = sc.mapping_id
                WHERE sc.id = ? AND sm.workspace_id = ?
                """,
                (conflict_id, workspace_id),
            ).fetchone()
        if not row:
            raise LookupError("Sync conflict not found")

        local_root = Path(row["local_path"]).resolve()
        rel_path = row["relative_path"]
        local_file = (local_root / rel_path).resolve()
        if local_root not in local_file.parents and local_file != local_root:
            raise ValueError("Unsafe conflict path")
        prefix = (row["remote_prefix"] or "").strip("/")
        remote_key = f"{prefix}/{rel_path}" if prefix else rel_path

        remote_obj = None
        with self.db.read() as conn:
            remote_obj = conn.execute(
                "SELECT id FROM objects WHERE workspace_id = ? AND bucket_id = ? AND object_key = ? AND is_deleted = 0",
                (workspace_id, row["bucket_id"], remote_key),
            ).fetchone()

        if resolution == "keep_local" and local_file.is_file():
            with open(local_file, "rb") as fh:
                await self.storage.put_object(
                    workspace_id=workspace_id, bucket_id=row["bucket_id"], object_key=remote_key, data=fh
                )
        elif resolution == "keep_remote" and remote_obj:
            await self._download_to_local(workspace_id, remote_obj["id"], local_file)
        elif resolution == "keep_both" and remote_obj:
            conflict_copy = local_file.parent / f"{local_file.name}.remote-conflict-{conflict_id[:8]}"
            await self._download_to_local(workspace_id, remote_obj["id"], conflict_copy)

        now = utcnow_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE sync_conflicts SET resolution = ?, resolved_at = ?
                WHERE id = ? AND mapping_id IN (SELECT id FROM sync_mappings WHERE workspace_id = ?)
                """,
                (resolution, now, conflict_id, workspace_id),
            )
        return {"id": conflict_id, "resolution": resolution, "resolved_at": now}
