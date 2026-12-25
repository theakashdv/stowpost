"""Open-source plugin SDK loader, manifest validator, and bounded execution context."""

from __future__ import annotations

import importlib.util
import inspect
import json
import logging
import re
import uuid
from pathlib import Path
from typing import Any

import httpx

from core.automation.engine import resolve_and_pin_webhook, validate_webhook_url
from core.metadata.db import Database, utcnow_iso

logger = logging.getLogger("stowpost.plugins")

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[+-][a-zA-Z0-9._-]+)?$")

ALLOWED_PLUGIN_CATEGORIES = frozenset(
    {
        "webhook",
        "transformer",
        "storage",
        "auth",
        "audit",
        "search",
        "automation",
        "analytics",
    }
)

ALLOWED_PLUGIN_PERMISSIONS = frozenset(
    {
        "objects:read",
        "objects:metadata",
        "events:receive",
        "webhooks:send",
        "audit:write",
        "tags:read",
        "tags:write",
    }
)

_MAX_PAYLOAD_BYTES = 256 * 1024


class PluginValidationError(ValueError):
    """Raised when a plugin manifest or entrypoint fails validation."""


class PluginPermissionError(PermissionError):
    """Raised when a plugin attempts an action outside its declared/granted permissions."""


def validate_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Validate required plugin manifest fields and enforce permission allowlist."""
    if not isinstance(manifest, dict):
        raise PluginValidationError("Plugin manifest must be a JSON object")

    required = ("name", "version", "category", "permissions", "entrypoint")
    missing = [field for field in required if field not in manifest]
    if missing:
        raise PluginValidationError(f"Plugin manifest missing required fields: {missing}")

    name = str(manifest["name"]).strip()
    if not _NAME_RE.match(name):
        raise PluginValidationError("Plugin name must be 2-64 lowercase alphanumeric, '-' or '_' characters")

    version = str(manifest["version"]).strip()
    if not _VERSION_RE.match(version):
        raise PluginValidationError("Plugin version must follow semver (e.g. 1.0.0)")

    category = str(manifest["category"]).strip().lower()
    if category not in ALLOWED_PLUGIN_CATEGORIES:
        raise PluginValidationError(f"Unsupported plugin category: {category!r}")

    permissions_raw = manifest["permissions"]
    if not isinstance(permissions_raw, list) or not all(isinstance(p, str) for p in permissions_raw):
        raise PluginValidationError("Plugin permissions must be a list of permission strings")
    permissions = [p.strip() for p in permissions_raw if p.strip()]
    unknown_perms = [p for p in permissions if p not in ALLOWED_PLUGIN_PERMISSIONS]
    if unknown_perms:
        raise PluginValidationError(f"Disallowed plugin permissions: {unknown_perms}")

    entrypoint = str(manifest["entrypoint"]).strip()
    if ":" not in entrypoint:
        raise PluginValidationError("Plugin entrypoint must use '<relative_file.py>:<Symbol>' format")
    rel_file, symbol = entrypoint.split(":", 1)
    rel_path = Path(rel_file)
    if (
        not rel_file.endswith(".py")
        or rel_path.is_absolute()
        or ".." in rel_path.parts
        or "\x00" in rel_file
    ):
        raise PluginValidationError(f"Unsafe plugin entrypoint file: {rel_file!r}")
    if not symbol.isidentifier():
        raise PluginValidationError(f"Invalid plugin entrypoint symbol: {symbol!r}")

    normalized = dict(manifest)
    normalized["name"] = name
    normalized["version"] = version
    normalized["category"] = category
    normalized["permissions"] = list(dict.fromkeys(permissions))
    normalized["entrypoint"] = f"{rel_file}:{symbol}"
    return normalized


class PluginContext:
    """Bounded runtime capability object passed to plugins (no raw DB/secrets access)."""

    def __init__(
        self,
        *,
        workspace_id: str,
        plugin_id: str,
        plugin_name: str,
        permissions: set[str] | frozenset[str],
        config: dict[str, Any],
        db: Database,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.workspace_id = workspace_id
        self.plugin_id = plugin_id
        self.plugin_name = plugin_name
        self.permissions = frozenset(permissions)
        self.config = dict(config)
        self._db = db
        self._http_client = http_client

    def has_permission(self, permission: str) -> bool:
        return permission in self.permissions

    def require_permission(self, permission: str) -> None:
        if permission not in self.permissions:
            raise PluginPermissionError(
                f"Plugin '{self.plugin_name}' lacks required permission '{permission}'"
            )

    def validate_url(self, url: str) -> str:
        self.require_permission("webhooks:send")
        return validate_webhook_url(url, allow_unresolved=(self._http_client is not None))

    async def http_post(self, url: str, json_body: dict[str, Any]) -> dict[str, Any]:
        self.require_permission("webhooks:send")
        safe_url, connect_url, host_headers, extensions = await resolve_and_pin_webhook(
            url, allow_unresolved=(self._http_client is not None)
        )
        if self._http_client is not None:
            resp = await self._http_client.post(safe_url, json=json_body)
        else:
            async with httpx.AsyncClient(timeout=5.0, follow_redirects=False) as client:
                resp = await client.post(
                    connect_url,
                    json=json_body,
                    headers=host_headers or None,
                    extensions=extensions or None,
                )
        return {"status_code": resp.status_code, "ok": resp.status_code < 400}

    def write_audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str,
        detail: dict[str, Any] | None = None,
    ) -> str:
        self.require_permission("audit:write")
        audit_id = str(uuid.uuid4())
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO audit_events
                (id, workspace_id, actor_id, actor_type, action, resource_type, resource_id, detail_json, request_id, created_at)
                VALUES (?, ?, ?, 'plugin', ?, ?, ?, ?, NULL, ?)
                """,
                (
                    audit_id,
                    self.workspace_id,
                    self.plugin_id,
                    action,
                    resource_type,
                    resource_id,
                    json.dumps(detail or {}),
                    utcnow_iso(),
                ),
            )
        return audit_id

    def get_object_metadata(self, object_id: str) -> dict[str, Any]:
        if not (self.has_permission("objects:metadata") or self.has_permission("objects:read")):
            raise PluginPermissionError(
                f"Plugin '{self.plugin_name}' lacks 'objects:metadata' or 'objects:read' permission"
            )
        now = utcnow_iso()
        with self._db.read() as conn:
            row = conn.execute(
                """
                SELECT id, bucket_id, object_key, mime_type, size_bytes, sha256, etag,
                       storage_class, created_at, updated_at
                FROM objects
                WHERE id = ? AND workspace_id = ? AND is_deleted = 0
                  AND (expires_at IS NULL OR expires_at > ?)
                """,
                (object_id, self.workspace_id, now),
            ).fetchone()
        if not row:
            raise LookupError("Object not found")
        return dict(row)


class PluginLoader:
    """Validates, registers, manages lifecycle, and runs STOWPOST plugins safely."""

    def __init__(
        self,
        db: Database,
        plugins_dir: Path | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.db = db
        self.plugins_dir = (plugins_dir or Path(__file__).resolve().parent).resolve()
        self._http_client = http_client

    def _resolve_plugin_dir(self, name: str, explicit_dir: Path | None = None) -> Path:
        if explicit_dir is not None:
            resolved = explicit_dir.resolve()
            if not resolved.is_dir():
                raise PluginValidationError(f"Plugin directory does not exist: {resolved}")
            return resolved
        candidates = [
            self.plugins_dir / name,
            self.plugins_dir / name.replace("-", "_"),
        ]
        for candidate in candidates:
            resolved = candidate.resolve()
            if self.plugins_dir in resolved.parents and resolved.is_dir():
                return resolved
        raise PluginValidationError(f"Plugin directory not found for '{name}'")

    def _load_entrypoint(self, manifest: dict[str, Any], plugin_dir: Path) -> Any:
        rel_file, symbol = str(manifest["entrypoint"]).split(":", 1)
        entry_path = (plugin_dir / rel_file).resolve()
        if plugin_dir.resolve() not in entry_path.parents or not entry_path.is_file():
            raise PluginValidationError(f"Plugin entrypoint not found inside plugin directory: {rel_file}")

        mod_name = f"stowpost_plugin_{manifest['name'].replace('-', '_')}_{uuid.uuid4().hex[:8]}"
        spec = importlib.util.spec_from_file_location(mod_name, entry_path)
        if spec is None or spec.loader is None:
            raise PluginValidationError(f"Unable to load plugin module: {entry_path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        target = getattr(module, symbol, None)
        if target is None:
            raise PluginValidationError(f"Entrypoint symbol '{symbol}' not found in {rel_file}")
        return target() if inspect.isclass(target) else target

    def discover_local_plugins(self) -> list[dict[str, Any]]:
        discovered: list[dict[str, Any]] = []
        if not self.plugins_dir.is_dir():
            return discovered
        for child in sorted(self.plugins_dir.iterdir()):
            manifest_path = child / "manifest.json"
            if child.is_dir() and manifest_path.is_file():
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
                validated = validate_manifest(raw)
                validated["_plugin_dir"] = str(child.resolve())
                discovered.append(validated)
        return discovered

    def register_plugin(
        self,
        workspace_id: str,
        manifest: dict[str, Any],
        config: dict[str, Any] | None = None,
        *,
        plugin_dir: Path | None = None,
        is_enabled: bool = True,
    ) -> dict[str, Any]:
        validated = validate_manifest(manifest)
        resolved_dir = self._resolve_plugin_dir(validated["name"], plugin_dir)
        on_disk_manifest_path = resolved_dir / "manifest.json"
        if not on_disk_manifest_path.is_file():
            raise PluginValidationError("Plugin directory is missing on-disk manifest.json")
        on_disk = validate_manifest(json.loads(on_disk_manifest_path.read_text(encoding="utf-8")))
        if validated["entrypoint"] != on_disk["entrypoint"]:
            raise PluginValidationError("Plugin entrypoint must match on-disk manifest.json")
        extra_perms = set(validated["permissions"]) - set(on_disk["permissions"])
        if extra_perms:
            raise PluginValidationError(
                f"Manifest cannot escalate beyond on-disk permissions: {sorted(extra_perms)}"
            )
        # Verify entrypoint resolves cleanly inside plugin_dir
        rel_file, _ = str(validated["entrypoint"]).split(":", 1)
        entry_path = (resolved_dir / rel_file).resolve()
        if resolved_dir not in entry_path.parents or not entry_path.is_file():
            raise PluginValidationError(f"Plugin entrypoint file does not exist: {rel_file}")

        stored_manifest = {k: v for k, v in validated.items() if not str(k).startswith("_")}
        stored_manifest["plugin_dir"] = str(resolved_dir)
        now = utcnow_iso()
        cfg = dict(config or {})

        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM plugins WHERE workspace_id = ? AND name = ?",
                (workspace_id, validated["name"]),
            ).fetchone()
            if existing:
                pid = existing["id"]
                conn.execute(
                    """
                    UPDATE plugins
                    SET version = ?, category = ?, manifest_json = ?, config_json = ?,
                        is_enabled = ?, updated_at = ?
                    WHERE id = ? AND workspace_id = ?
                    """,
                    (
                        validated["version"],
                        validated["category"],
                        json.dumps(stored_manifest),
                        json.dumps(cfg),
                        int(is_enabled),
                        now,
                        pid,
                        workspace_id,
                    ),
                )
            else:
                pid = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO plugins
                    (id, workspace_id, name, version, category, manifest_json, config_json, is_enabled, health_status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unknown', ?, ?)
                    """,
                    (
                        pid,
                        workspace_id,
                        validated["name"],
                        validated["version"],
                        validated["category"],
                        json.dumps(stored_manifest),
                        json.dumps(cfg),
                        int(is_enabled),
                        now,
                        now,
                    ),
                )
        return self.get_plugin(workspace_id, pid)

    def register_from_dir(
        self,
        workspace_id: str,
        plugin_dir: Path,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        manifest_file = plugin_dir / "manifest.json"
        if not manifest_file.is_file():
            raise PluginValidationError(f"manifest.json not found in {plugin_dir}")
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        return self.register_plugin(workspace_id, manifest, config, plugin_dir=plugin_dir)

    def list_plugins(self, workspace_id: str) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM plugins WHERE workspace_id = ? ORDER BY created_at DESC",
                (workspace_id,),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_plugin(self, workspace_id: str, plugin_id: str) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM plugins WHERE id = ? AND workspace_id = ?",
                (plugin_id, workspace_id),
            ).fetchone()
            if not row:
                raise LookupError("Plugin not found")
        return self._row_to_dict(row)

    @staticmethod
    def _row_to_dict(row) -> dict[str, Any]:
        data = dict(row)
        data["manifest"] = json.loads(data.pop("manifest_json") or "{}")
        data["config"] = json.loads(data.pop("config_json") or "{}")
        data["is_enabled"] = bool(data["is_enabled"])
        return data

    def set_enabled(self, workspace_id: str, plugin_id: str, enabled: bool) -> dict[str, Any]:
        now = utcnow_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE plugins SET is_enabled = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                (int(enabled), now, plugin_id, workspace_id),
            )
            if cur.rowcount == 0:
                raise LookupError("Plugin not found")
        return self.get_plugin(workspace_id, plugin_id)

    def enable_plugin(self, workspace_id: str, plugin_id: str) -> dict[str, Any]:
        return self.set_enabled(workspace_id, plugin_id, True)

    def disable_plugin(self, workspace_id: str, plugin_id: str) -> dict[str, Any]:
        return self.set_enabled(workspace_id, plugin_id, False)

    def check_health(self, workspace_id: str, plugin_id: str) -> dict[str, Any]:
        plugin = self.get_plugin(workspace_id, plugin_id)
        if not plugin["is_enabled"]:
            status, detail = "disabled", "Plugin is disabled"
        else:
            manifest = plugin["manifest"]
            pdir = Path(str(manifest.get("plugin_dir") or ""))
            try:
                resolved_dir = self._resolve_plugin_dir(plugin["name"], pdir if pdir.is_dir() else None)
                instance = self._load_entrypoint(manifest, resolved_dir)
                ctx = PluginContext(
                    workspace_id=workspace_id,
                    plugin_id=plugin_id,
                    plugin_name=plugin["name"],
                    permissions=set(manifest.get("permissions", [])),
                    config=plugin["config"],
                    db=self.db,
                    http_client=self._http_client,
                )
                if hasattr(instance, "health"):
                    h = instance.health(ctx)
                    status = str(h.get("status", "healthy"))
                    detail = str(h.get("detail", "ok"))
                else:
                    status, detail = "healthy", "Entrypoint loaded"
            except Exception as exc:
                logger.warning("Plugin health check failed for %s (%s): %s", plugin["name"], plugin_id, exc)
                status, detail = "unavailable", str(exc)

        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE plugins SET health_status = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                (status, utcnow_iso(), plugin_id, workspace_id),
            )
        return {"plugin_id": plugin_id, "name": plugin["name"], "status": status, "detail": detail}

    async def run_plugin(
        self,
        workspace_id: str,
        plugin_id: str,
        payload: dict[str, Any] | None = None,
        *,
        granted_permissions: list[str] | set[str] | None = None,
    ) -> dict[str, Any]:
        plugin = self.get_plugin(workspace_id, plugin_id)
        if not plugin["is_enabled"]:
            raise PluginPermissionError(f"Plugin '{plugin['name']}' is disabled")

        body = dict(payload or {})
        encoded = json.dumps(body)
        if len(encoded.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
            raise ValueError("Plugin execution payload exceeds 256 KiB limit")

        manifest = plugin["manifest"]
        declared_perms = set(manifest.get("permissions", []))
        if granted_permissions is not None:
            effective_perms = declared_perms.intersection(set(granted_permissions))
        else:
            effective_perms = declared_perms

        pdir = Path(str(manifest.get("plugin_dir") or ""))
        resolved_dir = self._resolve_plugin_dir(plugin["name"], pdir if pdir.is_dir() else None)
        instance = self._load_entrypoint(manifest, resolved_dir)

        ctx = PluginContext(
            workspace_id=workspace_id,
            plugin_id=plugin_id,
            plugin_name=plugin["name"],
            permissions=effective_perms,
            config=plugin["config"],
            db=self.db,
            http_client=self._http_client,
        )

        if hasattr(instance, "run"):
            res = instance.run(ctx, body)
        elif callable(instance):
            res = instance(ctx, body)
        else:
            raise PluginValidationError("Plugin entrypoint must expose a run(ctx, payload) method or be callable")

        if inspect.isawaitable(res):
            res = await res
        if not isinstance(res, dict):
            res = {"result": res}
        return {"plugin_id": plugin_id, "name": plugin["name"], "output": res}
