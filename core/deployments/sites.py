"""Static website hosting: safe ZIP/directory deployment, immutable releases, atomic activation, rollback, domains."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import secrets
import shutil
import stat
import uuid
import zipfile
from pathlib import Path

from core.config import StowpostConfig
from core.metadata.db import Database, utcnow_iso

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")


class DeploymentError(ValueError):
    """Raised on unsafe or invalid website deployment inputs."""


class SiteService:
    """Manages static website projects, immutable deployment versions, rollback, and custom domains."""

    def __init__(self, config: StowpostConfig, db: Database) -> None:
        self.config = config
        self.db = db
        self.sites_root = config.sites_root
        self.sites_root.mkdir(parents=True, exist_ok=True)

    def create_site(
        self,
        *,
        workspace_id: str,
        project_id: str,
        slug: str,
        name: str,
        spa_fallback: bool = True,
        not_found_page: str = "404.html",
        headers: dict[str, str] | None = None,
        redirects: list[dict[str, object]] | None = None,
    ) -> dict[str, object]:
        clean_slug = slug.strip().lower()
        if not _SLUG_RE.match(clean_slug):
            raise DeploymentError("Site slug must be 3-63 lowercase alphanumeric characters or hyphens")
        site_id = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            proj = conn.execute(
                "SELECT id FROM projects WHERE id = ? AND workspace_id = ?", (project_id, workspace_id)
            ).fetchone()
            if not proj:
                raise DeploymentError("Project not found in workspace")
            conn.execute(
                """
                INSERT INTO sites
                (id, workspace_id, project_id, slug, name, spa_fallback, not_found_page, headers_json, redirects_json, active_deployment_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (
                    site_id,
                    workspace_id,
                    project_id,
                    clean_slug,
                    name.strip(),
                    int(spa_fallback),
                    not_found_page.strip() or "404.html",
                    json.dumps(headers or {}),
                    json.dumps(redirects or []),
                    now,
                    now,
                ),
            )
        return self.get_site(site_id, workspace_id)

    def get_site(self, site_id: str, workspace_id: str | None = None) -> dict[str, object]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM sites WHERE id = ?", (site_id,)).fetchone()
            if not row or (workspace_id and row["workspace_id"] != workspace_id):
                raise DeploymentError("Site not found")
        out = dict(row)
        out["headers"] = json.loads(out.pop("headers_json") or "{}")
        out["redirects"] = json.loads(out.pop("redirects_json") or "[]")
        out["spa_fallback"] = bool(out["spa_fallback"])
        return out

    def get_site_by_slug(self, slug: str) -> dict[str, object] | None:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM sites WHERE slug = ?", (slug.strip().lower(),)).fetchone()
        if not row:
            return None
        out = dict(row)
        out["headers"] = json.loads(out.pop("headers_json") or "{}")
        out["redirects"] = json.loads(out.pop("redirects_json") or "[]")
        out["spa_fallback"] = bool(out["spa_fallback"])
        return out

    def deploy_zip(
        self, *, workspace_id: str, site_id: str, zip_bytes: bytes, source_type: str = "zip"
    ) -> dict[str, object]:
        if len(zip_bytes) > self.config.max_site_zip_bytes:
            raise DeploymentError("Deployment archive exceeds configured maximum size")
        site = self.get_site(site_id, workspace_id)
        deployment_id = str(uuid.uuid4())
        now = utcnow_iso()

        # Use unique deployment directory before transactional version assignment
        dest_dir = (self.sites_root / site["slug"] / f"rel_{deployment_id[:12]}").resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
        tmp_zip = dest_dir.parent / f".upload-{deployment_id}.zip"
        tmp_zip.write_bytes(zip_bytes)

        file_count = 0
        total_bytes = 0
        tree_hash = hashlib.sha256()

        try:
            with zipfile.ZipFile(tmp_zip, "r") as zf:
                infos = zf.infolist()
                non_dir_names = [i.filename for i in infos if not i.is_dir()]
                strip_prefix = ""
                if non_dir_names and all("/" in n for n in non_dir_names):
                    first_seg = non_dir_names[0].split("/", 1)[0]
                    if all(n.startswith(first_seg + "/") for n in non_dir_names) and "index.html" not in non_dir_names:
                        strip_prefix = first_seg + "/"

                for info in infos:
                    if info.is_dir():
                        continue
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == stat.S_IFLNK:
                        raise DeploymentError(f"Symlinks are forbidden in site deployments: {info.filename}")
                    rel_name = info.filename
                    if strip_prefix and rel_name.startswith(strip_prefix):
                        rel_name = rel_name[len(strip_prefix) :]
                    rel_parts = [p for p in rel_name.replace("\\", "/").split("/") if p]
                    if not rel_parts or any(p in (".", "..") or "\x00" in p for p in rel_parts):
                        raise DeploymentError(f"Unsafe path in deployment archive: {info.filename}")

                    file_count += 1
                    if file_count > self.config.max_site_files:
                        raise DeploymentError("Deployment exceeds maximum file count")
                    total_bytes += info.file_size
                    if total_bytes > self.config.max_site_zip_bytes * 4:
                        raise DeploymentError("Extracted deployment exceeds safety size ceiling")

                    target = (dest_dir / Path(*rel_parts)).resolve()
                    if dest_dir not in target.parents:
                        raise DeploymentError("Zip-slip path traversal blocked")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    content = zf.read(info)
                    target.write_bytes(content)
                    tree_hash.update("/".join(rel_parts).encode("utf-8"))
                    tree_hash.update(hashlib.sha256(content).digest())
        except Exception:
            shutil.rmtree(dest_dir, ignore_errors=True)
            raise
        finally:
            tmp_zip.unlink(missing_ok=True)

        if file_count == 0:
            shutil.rmtree(dest_dir, ignore_errors=True)
            raise DeploymentError("Deployment archive contains no files")

        checksum = tree_hash.hexdigest()
        log_text = f"Extracted {file_count} files ({total_bytes} bytes), checksum={checksum}"

        try:
            with self.db.transaction() as conn:
                row = conn.execute(
                    "SELECT COALESCE(MAX(version_number), 0) AS max_v FROM deployments WHERE site_id = ?", (site_id,)
                ).fetchone()
                next_version = int(row["max_v"]) + 1
                conn.execute(
                    "UPDATE deployments SET status = 'ready' WHERE site_id = ? AND status = 'active'",
                    (site_id,),
                )
                conn.execute(
                    """
                    INSERT INTO deployments
                    (id, site_id, version_number, source_type, status, storage_dir, file_count, total_bytes, checksum, build_log, is_immutable, created_at)
                    VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (deployment_id, site_id, next_version, source_type, str(dest_dir), file_count, total_bytes, checksum, log_text, now),
                )
                conn.execute(
                    "UPDATE sites SET active_deployment_id = ?, updated_at = ? WHERE id = ?",
                    (deployment_id, now, site_id),
                )
        except Exception:
            shutil.rmtree(dest_dir, ignore_errors=True)
            raise

        return self.get_deployment(deployment_id)

    def get_deployment(self, deployment_id: str) -> dict[str, object]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM deployments WHERE id = ?", (deployment_id,)).fetchone()
            if not row:
                raise DeploymentError("Deployment not found")
        return dict(row)

    def rollback(self, *, workspace_id: str, site_id: str, deployment_id: str) -> dict[str, object]:
        self.get_site(site_id, workspace_id)
        now = utcnow_iso()
        with self.db.transaction() as conn:
            target = conn.execute(
                "SELECT * FROM deployments WHERE id = ? AND site_id = ?", (deployment_id, site_id)
            ).fetchone()
            if not target:
                raise DeploymentError("Target deployment not found for site")
            if not Path(target["storage_dir"]).is_dir():
                raise DeploymentError("Target deployment files are missing on disk")
            conn.execute(
                "UPDATE deployments SET status = 'rolled_back' WHERE site_id = ? AND status = 'active'",
                (site_id,),
            )
            conn.execute("UPDATE deployments SET status = 'active' WHERE id = ?", (deployment_id,))
            conn.execute(
                "UPDATE sites SET active_deployment_id = ?, updated_at = ? WHERE id = ?",
                (deployment_id, now, site_id),
            )
        return self.get_deployment(deployment_id)

    def add_domain(self, *, workspace_id: str, site_id: str, hostname: str) -> dict[str, object]:
        self.get_site(site_id, workspace_id)
        clean_host = hostname.strip().lower().rstrip(".")
        if not clean_host or "/" in clean_host or " " in clean_host:
            raise DeploymentError("Invalid hostname")
        did = str(uuid.uuid4())
        token = f"stowpost-verify={secrets.token_hex(16)}"
        now = utcnow_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO domains (id, workspace_id, site_id, hostname, verification_token, is_verified, https_enabled, created_at, verified_at)
                VALUES (?, ?, ?, ?, ?, 0, 0, ?, NULL)
                """,
                (did, workspace_id, site_id, clean_host, token, now),
            )
        return {
            "id": did,
            "site_id": site_id,
            "hostname": clean_host,
            "verification_record_name": f"_stowpost.{clean_host}",
            "verification_token": token,
            "is_verified": False,
            "created_at": now,
        }

    def verify_domain(self, *, workspace_id: str, domain_id: str, supplied_token: str | None = None) -> dict[str, object]:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM domains WHERE id = ? AND workspace_id = ?", (domain_id, workspace_id)
            ).fetchone()
            if not row:
                raise DeploymentError("Domain not found")
            if supplied_token is not None and not secrets.compare_digest(supplied_token.strip(), row["verification_token"]):
                raise DeploymentError("Domain verification token mismatch")
            if supplied_token is None:
                raise DeploymentError(
                    f"Add TXT record at _stowpost.{row['hostname']} with value '{row['verification_token']}' and supply token or DNS check"
                )
            conn.execute(
                "UPDATE domains SET is_verified = 1, verified_at = ? WHERE id = ? AND workspace_id = ?",
                (now, domain_id, workspace_id),
            )
        return {"id": domain_id, "hostname": row["hostname"], "is_verified": True, "verified_at": now}

    def resolve_site_file(self, slug_or_host: str, req_path: str, by_host: bool = False) -> tuple[Path, str, dict[str, str], int]:
        with self.db.read() as conn:
            if by_host:
                site = conn.execute(
                    """
                    SELECT s.* FROM sites s
                    JOIN domains d ON d.site_id = s.id
                    WHERE d.hostname = ? AND d.is_verified = 1
                    """,
                    (slug_or_host.lower().split(":")[0],),
                ).fetchone()
            else:
                site = conn.execute("SELECT * FROM sites WHERE slug = ?", (slug_or_host.lower(),)).fetchone()
            if not site or not site["active_deployment_id"]:
                raise DeploymentError("No active deployment for site")
            dep = conn.execute("SELECT * FROM deployments WHERE id = ?", (site["active_deployment_id"],)).fetchone()
            if not dep:
                raise DeploymentError("Active deployment missing")

        root = Path(dep["storage_dir"]).resolve()
        clean_req = req_path.strip().lstrip("/")
        if not clean_req:
            clean_req = "index.html"
        parts = [p for p in clean_req.split("/") if p]
        if any(p in (".", "..") or "\x00" in p for p in parts):
            raise DeploymentError("Invalid path")

        candidate = (root / Path(*parts)).resolve() if parts else (root / "index.html").resolve()
        if candidate.is_dir():
            candidate = candidate / "index.html"

        headers = json.loads(site["headers_json"] or "{}")
        status_code = 200
        if not candidate.is_file() or (candidate != root and root not in candidate.parents):
            not_found = (root / (site["not_found_page"] or "404.html")).resolve()
            if site["spa_fallback"] and (root / "index.html").is_file() and "." not in (parts[-1] if parts else ""):
                candidate = (root / "index.html").resolve()
            elif not_found.is_file():
                candidate = not_found
                status_code = 404
            else:
                raise FileNotFoundError("Asset not found")

        mime = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        return candidate, mime, headers, status_code
