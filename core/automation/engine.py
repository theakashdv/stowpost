"""Declarative YAML/JSON automation workflow engine with SSRF protection and loop prevention."""

from __future__ import annotations

import asyncio
import fnmatch
import ipaddress
import json
import logging
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
import yaml

from core.config import StowpostConfig
from core.media.images import IMAGE_PRESETS, ImageService, ImageTransformRequest
from core.metadata.db import Database, utcnow_iso
from core.storage.service import StorageService

logger = logging.getLogger("stowpost.automation")

ALLOWED_ACTIONS = frozenset(
    {
        "generate_variants",
        "create_thumbnail",
        "write_audit",
        "schedule_cleanup",
        "trigger_webhook",
    }
)

ALLOWED_CONDITIONS = frozenset(
    {
        "mime_prefix",
        "mime_type",
        "content_type",
        "min_size_bytes",
        "max_size_bytes",
        "key_prefix",
        "key_glob",
        "tag",
    }
)

MAX_WORKFLOW_DEPTH = 3
_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")


class SsrfBlockedError(ValueError):
    """Raised when a webhook target violates SSRF private/internal IP restrictions."""


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return _is_blocked_ip(ip.ipv4_mapped)
        if getattr(ip, "sixtofour", None) is not None and _is_blocked_ip(ip.sixtofour):
            return True
        teredo = getattr(ip, "teredo", None)
        if teredo is not None and any(_is_blocked_ip(t) for t in teredo):
            return True
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return True
    return False


def sanitize_url_for_log(url: str) -> str:
    """Strip query parameters, fragments, and credentials before persisting webhook URLs."""
    parsed = urlparse(url.strip())
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))


def _validate_and_resolve_sync(url: str, *, allow_unresolved: bool = False) -> tuple[str, list[str]]:
    cleaned = url.strip()
    if not cleaned:
        raise SsrfBlockedError("Webhook URL cannot be empty")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise SsrfBlockedError("Webhook URL scheme must be http or https")
    if parsed.username or parsed.password:
        raise SsrfBlockedError("Webhook URL must not contain embedded credentials")
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise SsrfBlockedError("Webhook URL must contain a valid hostname")
    if hostname in ("localhost", "ip6-localhost", "ip6-loopback") or hostname.endswith(
        (".localhost", ".local", ".internal")
    ):
        raise SsrfBlockedError(f"Blocked internal webhook hostname: {hostname}")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_blocked_ip(literal_ip):
            raise SsrfBlockedError(f"Blocked non-public webhook IP: {literal_ip}")
        return cleaned, [str(literal_ip)]

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        if allow_unresolved:
            return cleaned, []
        raise SsrfBlockedError(f"Failed to resolve webhook hostname {hostname}: {exc}") from exc

    if not addr_infos:
        raise SsrfBlockedError(f"Webhook hostname resolved to no addresses: {hostname}")

    resolved_ips: list[str] = []
    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        resolved_ip = ipaddress.ip_address(ip_str)
        if _is_blocked_ip(resolved_ip):
            raise SsrfBlockedError(f"Webhook hostname {hostname} resolved to blocked IP: {resolved_ip}")
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    return cleaned, resolved_ips


def validate_webhook_url(url: str, *, allow_unresolved: bool = False) -> str:
    """Validate an outbound webhook URL and block all private/loopback/link-local targets."""
    cleaned, _ = _validate_and_resolve_sync(url, allow_unresolved=allow_unresolved)
    return cleaned


async def resolve_and_pin_webhook(
    url: str, *, allow_unresolved: bool = False
) -> tuple[str, str, dict[str, str], dict[str, Any]]:
    """Resolve DNS asynchronously off the event loop and pin connection to a verified public IP."""
    cleaned, resolved_ips = await asyncio.to_thread(
        _validate_and_resolve_sync, url, allow_unresolved=allow_unresolved
    )
    parsed = urlparse(cleaned)
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    headers: dict[str, str] = {}
    extensions: dict[str, Any] = {}
    connect_url = cleaned
    if resolved_ips and parsed.hostname:
        pinned = resolved_ips[0]
        ip_netloc = f"[{pinned}]" if ":" in pinned else pinned
        if parsed.port:
            ip_netloc = f"{ip_netloc}:{parsed.port}"
        connect_url = urlunparse(
            (parsed.scheme, ip_netloc, parsed.path or "/", parsed.params, parsed.query, "")
        )
        headers["Host"] = parsed.netloc
        if parsed.scheme.lower() == "https" and hostname != pinned:
            extensions["sni_hostname"] = hostname
    return cleaned, connect_url, headers, extensions


def _parse_workflow_spec(spec: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(spec, str):
        loaded = yaml.safe_load(spec)
        if not isinstance(loaded, dict):
            raise ValueError("Workflow specification must decode to a mapping/object")
        raw = loaded
    elif isinstance(spec, dict):
        raw = dict(spec)
    else:
        raise ValueError("Workflow specification must be a YAML/JSON string or dict")

    name = str(raw.get("name", "")).strip()
    if not name or len(name) > 120:
        raise ValueError("Workflow name must be between 1 and 120 characters")

    on_block = raw.get("on") if "on" in raw else raw.get(True)
    if isinstance(on_block, dict):
        event_type = str(on_block.get("event", "")).strip()
        bucket_raw = on_block.get("bucket")
        bucket_filter = str(bucket_raw).strip() if bucket_raw is not None and str(bucket_raw).strip() else None
    else:
        event_type = str(raw.get("event_type", "")).strip()
        bucket_raw = raw.get("bucket_filter")
        bucket_filter = str(bucket_raw).strip() if bucket_raw is not None and str(bucket_raw).strip() else None

    if not event_type:
        raise ValueError("Workflow must specify on.event (or event_type)")

    conditions = raw.get("conditions") or {}
    if not isinstance(conditions, dict):
        raise ValueError("Workflow conditions must be a mapping")
    unknown_conds = set(conditions.keys()) - ALLOWED_CONDITIONS
    if unknown_conds:
        raise ValueError(f"Unsupported workflow conditions: {sorted(unknown_conds)}")

    actions = raw.get("actions")
    if not isinstance(actions, list) or not actions:
        raise ValueError("Workflow must define a non-empty list of actions")
    if len(actions) > 20:
        raise ValueError("Workflow cannot define more than 20 actions")

    normalized_actions: list[dict[str, Any]] = []
    for idx, raw_action in enumerate(actions):
        if not isinstance(raw_action, dict):
            raise ValueError(f"Workflow action at index {idx} must be a mapping")
        action = dict(raw_action)
        if "type" not in action and len(action) == 1:
            shorthand_key, shorthand_val = next(iter(action.items()))
            if isinstance(shorthand_val, dict):
                action = {"type": shorthand_key, **shorthand_val}
            elif isinstance(shorthand_val, bool):
                if not shorthand_val:
                    raise ValueError(f"Workflow shorthand action {shorthand_key!r} cannot be false")
                action = {"type": shorthand_key}
            else:
                action = {"type": shorthand_key, "value": shorthand_val}
        atype = str(action.get("type", "")).strip()
        if atype not in ALLOWED_ACTIONS:
            raise ValueError(f"Unsupported or disallowed workflow action: {atype!r}")
        if atype == "trigger_webhook":
            url = str(action.get("url", "")).strip()
            validate_webhook_url(url, allow_unresolved=True)
        normalized_actions.append(action)

    return {
        "name": name,
        "event_type": event_type,
        "bucket_filter": bucket_filter,
        "conditions": dict(conditions),
        "actions": normalized_actions,
    }


class WorkflowEngine:
    """Evaluates and executes declarative workflows safely with no shell execution."""

    def __init__(
        self,
        config: StowpostConfig,
        db: Database,
        storage: StorageService | None = None,
        images: ImageService | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.storage = storage
        self.images = images
        self._http_client = http_client

    def create_workflow(
        self,
        workspace_id: str,
        spec: str | dict[str, Any],
        *,
        is_enabled: bool = True,
    ) -> dict[str, Any]:
        parsed = _parse_workflow_spec(spec)
        wid = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM workflows WHERE workspace_id = ? AND name = ?",
                (workspace_id, parsed["name"]),
            ).fetchone()
            if existing:
                raise ValueError(f"Workflow '{parsed['name']}' already exists in workspace")
            conn.execute(
                """
                INSERT INTO workflows
                (id, workspace_id, name, event_type, bucket_filter, conditions_json, actions_json, is_enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wid,
                    workspace_id,
                    parsed["name"],
                    parsed["event_type"],
                    parsed["bucket_filter"],
                    json.dumps(parsed["conditions"]),
                    json.dumps(parsed["actions"]),
                    int(is_enabled),
                    now,
                    now,
                ),
            )
        return self.get_workflow(workspace_id, wid)

    def get_workflow(self, workspace_id: str, workflow_id: str) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM workflows WHERE id = ? AND workspace_id = ?",
                (workflow_id, workspace_id),
            ).fetchone()
            if not row:
                raise LookupError("Workflow not found")
        return self._row_to_dict(row)

    def list_workflows(self, workspace_id: str) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM workflows WHERE workspace_id = ? ORDER BY created_at DESC",
                (workspace_id,),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def delete_workflow(self, workspace_id: str, workflow_id: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM workflows WHERE id = ? AND workspace_id = ?",
                (workflow_id, workspace_id),
            )
            if cur.rowcount == 0:
                raise LookupError("Workflow not found")
        return {"id": workflow_id, "deleted": True}

    def list_runs(
        self,
        workspace_id: str,
        *,
        workflow_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        bounded_limit = max(1, min(int(limit), 200))
        with self.db.read() as conn:
            if workflow_id:
                rows = conn.execute(
                    """
                    SELECT * FROM workflow_runs
                    WHERE workspace_id = ? AND workflow_id = ?
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (workspace_id, workflow_id, bounded_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM workflow_runs
                    WHERE workspace_id = ?
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (workspace_id, bounded_limit),
                ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["detail"] = json.loads(item.pop("detail_json") or "{}")
            out.append(item)
        return out

    @staticmethod
    def _row_to_dict(row) -> dict[str, Any]:
        data = dict(row)
        data["conditions"] = json.loads(data.pop("conditions_json") or "{}")
        data["actions"] = json.loads(data.pop("actions_json") or "[]")
        data["is_enabled"] = bool(data["is_enabled"])
        return data

    def _matches_bucket(self, bucket_filter: str | None, event: dict[str, Any]) -> bool:
        if not bucket_filter:
            return True
        bucket_id = str(event.get("bucket_id") or "")
        bucket_name = str(event.get("bucket_name") or "")
        if bucket_id == bucket_filter or bucket_name == bucket_filter:
            return True
        if bucket_name and fnmatch.fnmatch(bucket_name, bucket_filter):
            return True
        return False

    def _matches_conditions(self, workspace_id: str, conditions: dict[str, Any], event: dict[str, Any]) -> bool:
        if not conditions:
            return True
        mime_type = str(event.get("mime_type") or "")
        object_key = str(event.get("object_key") or "")
        size_bytes = int(event.get("size_bytes") or 0)

        if "mime_prefix" in conditions:
            if not mime_type.startswith(str(conditions["mime_prefix"])):
                return False
        if "mime_type" in conditions:
            expected = conditions["mime_type"]
            if isinstance(expected, list):
                if mime_type not in [str(x) for x in expected]:
                    return False
            elif mime_type != str(expected):
                return False
        if "content_type" in conditions:
            expected = conditions["content_type"]
            if isinstance(expected, list):
                if not any(fnmatch.fnmatch(mime_type, str(pat)) for pat in expected):
                    return False
            elif not fnmatch.fnmatch(mime_type, str(expected)):
                return False
        if "min_size_bytes" in conditions and size_bytes < int(conditions["min_size_bytes"]):
            return False
        if "max_size_bytes" in conditions and size_bytes > int(conditions["max_size_bytes"]):
            return False
        if "key_prefix" in conditions and not object_key.startswith(str(conditions["key_prefix"])):
            return False
        if "key_glob" in conditions and not fnmatch.fnmatch(object_key, str(conditions["key_glob"])):
            return False
        if "tag" in conditions:
            req_tag = str(conditions["tag"]).strip().lower()
            event_tags = {str(t).strip().lower() for t in event.get("tags", []) if isinstance(t, str)}
            if req_tag not in event_tags:
                obj_id = event.get("object_id")
                if not obj_id:
                    return False
                with self.db.read() as conn:
                    has_tag = conn.execute(
                        "SELECT 1 FROM object_tags WHERE workspace_id = ? AND object_id = ? AND tag = ?",
                        (workspace_id, str(obj_id), req_tag),
                    ).fetchone()
                if not has_tag:
                    return False
        return True

    def _record_run(
        self,
        *,
        workflow_id: str,
        workspace_id: str,
        event_id: str,
        status: str,
        detail: dict[str, Any],
    ) -> dict[str, Any]:
        run_id = str(uuid.uuid4())
        now = utcnow_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO workflow_runs (id, workflow_id, workspace_id, event_id, status, detail_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, workflow_id, workspace_id, event_id, status, json.dumps(detail), now),
            )
        return {
            "id": run_id,
            "workflow_id": workflow_id,
            "workspace_id": workspace_id,
            "event_id": event_id,
            "status": status,
            "detail": detail,
            "created_at": now,
        }

    def _has_existing_run(self, workflow_id: str, event_id: str) -> bool:
        with self.db.read() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM workflow_runs
                WHERE workflow_id = ? AND event_id = ? AND status IN ('completed', 'failed')
                LIMIT 1
                """,
                (workflow_id, event_id),
            ).fetchone()
        return row is not None

    async def run_workflow(
        self,
        workspace_id: str,
        workflow_id: str,
        event: dict[str, Any] | None = None,
        *,
        dry_run: bool = False,
        _depth: int = 0,
        _seen_workflows: set[str] | None = None,
    ) -> dict[str, Any]:
        wf = self.get_workflow(workspace_id, workflow_id)
        payload = dict(event or {})
        event_id = str(payload.get("event_id") or uuid.uuid4())
        payload["event_id"] = event_id
        seen = set(_seen_workflows or set())

        # Loop prevention: recursion depth, cycle detection, and idempotent event_id guard
        if _depth >= MAX_WORKFLOW_DEPTH or workflow_id in seen:
            return self._record_run(
                workflow_id=workflow_id,
                workspace_id=workspace_id,
                event_id=event_id,
                status="skipped",
                detail={"reason": "loop_prevented", "depth": _depth},
            )
        if not dry_run and self._has_existing_run(workflow_id, event_id):
            return self._record_run(
                workflow_id=workflow_id,
                workspace_id=workspace_id,
                event_id=event_id,
                status="skipped",
                detail={"reason": "duplicate_event_loop_prevented", "event_id": event_id},
            )

        if not wf["is_enabled"] and not dry_run:
            return self._record_run(
                workflow_id=workflow_id,
                workspace_id=workspace_id,
                event_id=event_id,
                status="skipped",
                detail={"reason": "workflow_disabled"},
            )

        # Hydrate object fields from DB when only object_id is provided
        if payload.get("object_id") and (
            "mime_type" not in payload or "object_key" not in payload or "bucket_id" not in payload
        ):
            with self.db.read() as conn:
                obj = conn.execute(
                    """
                    SELECT o.bucket_id, o.object_key, o.mime_type, o.size_bytes, b.name AS bucket_name
                    FROM objects o
                    JOIN buckets b ON b.id = o.bucket_id
                    WHERE o.id = ? AND o.workspace_id = ? AND o.is_deleted = 0
                    """,
                    (str(payload["object_id"]), workspace_id),
                ).fetchone()
            if obj:
                payload.setdefault("bucket_id", obj["bucket_id"])
                payload.setdefault("bucket_name", obj["bucket_name"])
                payload.setdefault("object_key", obj["object_key"])
                payload.setdefault("mime_type", obj["mime_type"])
                payload.setdefault("size_bytes", obj["size_bytes"])

        if not self._matches_bucket(wf["bucket_filter"], payload):
            return self._record_run(
                workflow_id=workflow_id,
                workspace_id=workspace_id,
                event_id=event_id,
                status="skipped",
                detail={"reason": "bucket_filter_mismatch"},
            )

        if not self._matches_conditions(workspace_id, wf["conditions"], payload):
            return self._record_run(
                workflow_id=workflow_id,
                workspace_id=workspace_id,
                event_id=event_id,
                status="skipped",
                detail={"reason": "conditions_not_met"},
            )

        seen.add(workflow_id)
        action_results: list[dict[str, Any]] = []

        if dry_run:
            for action in wf["actions"]:
                atype = action["type"]
                if atype == "trigger_webhook":
                    validate_webhook_url(
                        str(action["url"]),
                        allow_unresolved=(self._http_client is not None),
                    )
                action_results.append({"type": atype, "planned": True, "config": action})
            return self._record_run(
                workflow_id=workflow_id,
                workspace_id=workspace_id,
                event_id=event_id,
                status="dry_run",
                detail={"dry_run": True, "actions": action_results},
            )

        try:
            for action in wf["actions"]:
                res = await self._execute_action(
                    workspace_id=workspace_id,
                    workflow_id=workflow_id,
                    event_id=event_id,
                    action=action,
                    payload=payload,
                )
                action_results.append(res)
            return self._record_run(
                workflow_id=workflow_id,
                workspace_id=workspace_id,
                event_id=event_id,
                status="completed",
                detail={"actions": action_results},
            )
        except Exception as exc:
            logger.warning("Workflow %s failed: %s", workflow_id, exc)
            return self._record_run(
                workflow_id=workflow_id,
                workspace_id=workspace_id,
                event_id=event_id,
                status="failed",
                detail={"error": str(exc), "completed_actions": action_results},
            )

    async def dispatch_event(
        self,
        workspace_id: str,
        event_type: str,
        event: dict[str, Any],
        *,
        dry_run: bool = False,
        _depth: int = 0,
        _seen_workflows: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        if _depth >= MAX_WORKFLOW_DEPTH:
            return []
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT id FROM workflows
                WHERE workspace_id = ? AND event_type = ? AND is_enabled = 1
                ORDER BY created_at ASC
                """,
                (workspace_id, event_type),
            ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            res = await self.run_workflow(
                workspace_id,
                row["id"],
                event,
                dry_run=dry_run,
                _depth=_depth,
                _seen_workflows=_seen_workflows,
            )
            results.append(res)
        return results

    async def _execute_action(
        self,
        *,
        workspace_id: str,
        workflow_id: str,
        event_id: str,
        action: dict[str, Any],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        atype = action["type"]

        if atype in ("generate_variants", "create_thumbnail"):
            obj_id = str(payload.get("object_id") or "")
            if not obj_id:
                raise ValueError(f"{atype} requires object_id in event payload")
            if self.storage is None or self.images is None:
                raise RuntimeError(f"StorageService and ImageService required for {atype}")
            record, stream = await self.storage.open_object_stream(obj_id, workspace_id)
            buf = bytearray()
            max_bytes = min(self.config.max_upload_bytes, 64 * 1024 * 1024)
            async for chunk in stream:
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise ValueError("Source image exceeds workflow processing limit")
            preset_names = (
                ["thumbnail"]
                if atype == "create_thumbnail"
                else [str(p).lower() for p in action.get("presets", ["thumbnail", "card"])]
            )
            generated: list[dict[str, Any]] = []
            for pname in preset_names:
                preset = IMAGE_PRESETS.get(pname)
                if not preset:
                    raise ValueError(f"Unknown image preset: {pname}")
                req = ImageTransformRequest(
                    width=int(preset["w"]),  # type: ignore[arg-type]
                    height=int(preset["h"]),  # type: ignore[arg-type]
                    fit=str(preset["fit"]),
                    fmt=str(preset["format"]),
                    quality=int(preset["q"]),  # type: ignore[arg-type]
                )
                out_bytes, mime_type, etag, hit = await self.images.render_variant(
                    object_id=obj_id,
                    workspace_id=workspace_id,
                    version_id=str(record["current_version_id"]),
                    original_bytes=bytes(buf),
                    original_mime=str(record["mime_type"]),
                    req=req,
                )
                generated.append(
                    {"preset": pname, "mime_type": mime_type, "size_bytes": len(out_bytes), "etag": etag, "cache_hit": hit}
                )
            return {"type": atype, "object_id": obj_id, "variants": generated}

        if atype == "write_audit":
            audit_id = str(uuid.uuid4())
            audit_action = str(action.get("action") or "workflow.audit")
            resource_type = str(action.get("resource_type") or ("object" if payload.get("object_id") else "workflow"))
            resource_id = str(payload.get("object_id") or workflow_id)
            detail = {
                "workflow_id": workflow_id,
                "event_id": event_id,
                "note": str(action.get("message") or ""),
            }
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO audit_events
                    (id, workspace_id, actor_id, actor_type, action, resource_type, resource_id, detail_json, request_id, created_at)
                    VALUES (?, ?, ?, 'workflow', ?, ?, ?, ?, NULL, ?)
                    """,
                    (audit_id, workspace_id, workflow_id, audit_action, resource_type, resource_id, json.dumps(detail), utcnow_iso()),
                )
            return {"type": "write_audit", "audit_id": audit_id, "action": audit_action}

        if atype == "schedule_cleanup":
            obj_id = str(payload.get("object_id") or "")
            if not obj_id:
                raise ValueError("schedule_cleanup requires object_id in event payload")
            ttl_seconds = int(action.get("ttl_seconds", 3600))
            if ttl_seconds <= 0:
                raise ValueError("ttl_seconds must be positive")
            now = utcnow_iso()
            expires_at = (datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            with self.db.transaction() as conn:
                cur = conn.execute(
                    "UPDATE objects SET expires_at = ?, updated_at = ? WHERE id = ? AND workspace_id = ? AND is_deleted = 0",
                    (expires_at, now, obj_id, workspace_id),
                )
                if cur.rowcount == 0:
                    raise ValueError(f"Object not found for cleanup scheduling: {obj_id}")
                conn.execute(
                    """
                    INSERT OR REPLACE INTO temporary_objects
                    (id, workspace_id, object_id, category, ttl_seconds, expires_at, expired_locked, cleaned_at, created_at)
                    VALUES (?, ?, ?, 'workflow_cleanup', ?, ?, 0, NULL, ?)
                    """,
                    (str(uuid.uuid4()), workspace_id, obj_id, ttl_seconds, expires_at, now),
                )
            return {"type": "schedule_cleanup", "object_id": obj_id, "expires_at": expires_at}

        if atype == "trigger_webhook":
            raw_url = str(action.get("url") or "")
            safe_url, connect_url, host_headers, extensions = await resolve_and_pin_webhook(
                raw_url, allow_unresolved=(self._http_client is not None)
            )
            webhook_body = {
                "workflow_id": workflow_id,
                "workspace_id": workspace_id,
                "event_id": event_id,
                "event": payload,
                "sent_at": utcnow_iso(),
            }
            if self._http_client is not None:
                resp = await self._http_client.post(safe_url, json=webhook_body)
            else:
                async with httpx.AsyncClient(timeout=5.0, follow_redirects=False) as client:
                    resp = await client.post(
                        connect_url,
                        json=webhook_body,
                        headers=host_headers or None,
                        extensions=extensions or None,
                    )
            if resp.status_code >= 400:
                raise RuntimeError(f"Webhook returned HTTP {resp.status_code}")
            return {"type": "trigger_webhook", "url": sanitize_url_for_log(safe_url), "status_code": resp.status_code}

        raise ValueError(f"Unsupported action type: {atype}")
