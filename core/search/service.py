"""Parameterized operator search and FTS5 query service for STOWPOST v2.0."""

from __future__ import annotations

import json
import re
import shlex
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from core.metadata.db import Database, utcnow_iso

_SIZE_RE = re.compile(r"^(>=|<=|>|<|=)?\s*(\d+(?:\.\d+)?)\s*(B|KB|KIB|MB|MIB|GB|GIB|TB|TIB)?$", re.IGNORECASE)
_DURATION_RE = re.compile(r"^(>=|<=|>|<|=)?\s*(\d+)\s*(m|h|d|w)$", re.IGNORECASE)

_SIZE_MULTIPLIERS: dict[str, int] = {
    "B": 1,
    "KB": 1024,
    "KIB": 1024,
    "MB": 1024**2,
    "MIB": 1024**2,
    "GB": 1024**3,
    "GIB": 1024**3,
    "TB": 1024**4,
    "TIB": 1024**4,
}

_SQL_CMP_OPS: dict[str, str] = {
    ">": ">",
    ">=": ">=",
    "<": "<",
    "<=": "<=",
    "=": "=",
}

_KNOWN_OPERATORS = {"type", "mime", "class", "ext", "sha", "size", "modified", "tag", "provider", "is", "expires"}


def _parse_size_expr(raw: str) -> tuple[str, int]:
    match = _SIZE_RE.match(raw.strip())
    if not match:
        raise ValueError(f"Invalid size operator value: {raw!r}")
    op_raw, num_str, unit_raw = match.groups()
    op = _SQL_CMP_OPS[op_raw or "="]
    unit = (unit_raw or "B").upper()
    num = float(num_str)
    if num < 0:
        raise ValueError("Size filter cannot be negative")
    return op, int(num * _SIZE_MULTIPLIERS[unit])


def _parse_duration_expr(raw: str, name: str) -> tuple[str | None, timedelta]:
    match = _DURATION_RE.match(raw.strip())
    if not match:
        raise ValueError(f"Invalid {name} operator value: {raw!r}")
    op_raw, amount_str, unit_raw = match.groups()
    amount = int(amount_str)
    if amount <= 0:
        raise ValueError(f"{name} duration must be positive")
    unit = unit_raw.lower()
    if unit == "m":
        delta = timedelta(minutes=amount)
    elif unit == "h":
        delta = timedelta(hours=amount)
    elif unit == "d":
        delta = timedelta(days=amount)
    else:
        delta = timedelta(weeks=amount)
    return op_raw, delta


def _sanitize_text(value: str, max_len: int = 512) -> str:
    cleaned = "".join(ch for ch in value if ch >= " " or ch in ("\t", "\n"))
    if len(cleaned) > max_len:
        return cleaned[:max_len]
    return cleaned


class SearchService:
    """Executes workspace-scoped, parameterized search queries with DAM operators and FTS5."""

    MAX_LIMIT = 200

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _tokenize(query: str) -> list[str]:
        stripped = query.strip()
        if not stripped:
            return []
        try:
            return shlex.split(stripped)
        except ValueError:
            return stripped.split()

    def search(
        self,
        workspace_id: str,
        query: str = "",
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Search non-deleted, non-expired objects strictly within workspace_id."""
        bounded_limit = max(1, min(int(limit), self.MAX_LIMIT))
        bounded_offset = max(0, int(offset))
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        clauses: list[str] = [
            "o.workspace_id = ?",
            "o.is_deleted = 0",
            "(o.expires_at IS NULL OR o.expires_at > ?)",
        ]
        params: list[object] = [workspace_id, now_iso]
        fts_terms: list[str] = []
        parsed_ops: list[dict[str, str]] = []

        for token in self._tokenize(query):
            if ":" in token:
                op_name, op_val = token.split(":", 1)
                op_key = op_name.lower()
                if op_key in _KNOWN_OPERATORS:
                    if not op_val:
                        raise ValueError(f"Operator {op_key}: requires a value")
                    self._apply_operator(
                        op_key=op_key,
                        op_val=op_val,
                        workspace_id=workspace_id,
                        now_dt=now_dt,
                        now_iso=now_iso,
                        clauses=clauses,
                        params=params,
                    )
                    parsed_ops.append({"operator": op_key, "value": op_val})
                    continue
            cleaned_term = token.replace('"', "").strip()
            if cleaned_term:
                fts_terms.append(f'"{cleaned_term}"*')

        if fts_terms:
            clauses.append("o.id IN (SELECT object_id FROM objects_fts WHERE objects_fts MATCH ?)")
            params.append(" ".join(fts_terms))

        where_sql = " AND ".join(clauses)

        with self.db.read() as conn:
            try:
                total_row = conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM objects o WHERE {where_sql}",
                    tuple(params),
                ).fetchone()
                total = int(total_row["cnt"]) if total_row else 0

                rows = conn.execute(
                    f"""
                    SELECT o.id, o.workspace_id, o.project_id, o.bucket_id, o.object_key,
                           o.current_version_id, o.mime_type, o.size_bytes, o.sha256, o.etag,
                           o.storage_class, o.availability_state, o.metadata_json,
                           o.expires_at, o.created_at, o.updated_at
                    FROM objects o
                    WHERE {where_sql}
                    ORDER BY o.updated_at DESC, o.created_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (*params, bounded_limit, bounded_offset),
                ).fetchall()
            except sqlite3.OperationalError as exc:
                raise ValueError(f"Invalid search query syntax: {exc}") from exc

            obj_ids = [r["id"] for r in rows]
            tags_by_obj: dict[str, list[dict[str, str]]] = {oid: [] for oid in obj_ids}
            if obj_ids:
                placeholders = ",".join("?" for _ in obj_ids)
                tag_rows = conn.execute(
                    f"""
                    SELECT object_id, tag, color
                    FROM object_tags
                    WHERE workspace_id = ? AND object_id IN ({placeholders})
                    ORDER BY tag ASC
                    """,
                    (workspace_id, *obj_ids),
                ).fetchall()
                for tr in tag_rows:
                    tags_by_obj[tr["object_id"]].append({"tag": tr["tag"], "color": tr["color"]})

        items: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["object_key"] = _sanitize_text(str(item["object_key"]))
            try:
                raw_meta = json.loads(item.pop("metadata_json") or "{}")
            except json.JSONDecodeError:
                raw_meta = {}
            item["metadata"] = raw_meta if isinstance(raw_meta, dict) else {}
            item["tags"] = tags_by_obj.get(r["id"], [])
            items.append(item)

        return {
            "query": query,
            "operators": parsed_ops,
            "fts_terms": fts_terms,
            "items": items,
            "total": total,
            "limit": bounded_limit,
            "offset": bounded_offset,
            "has_more": (bounded_offset + len(items)) < total,
        }

    def _apply_operator(
        self,
        *,
        op_key: str,
        op_val: str,
        workspace_id: str,
        now_dt: datetime,
        now_iso: str,
        clauses: list[str],
        params: list[object],
    ) -> None:
        if op_key == "type":
            kind = op_val.strip().lower()
            if kind == "image":
                clauses.append("o.mime_type LIKE 'image/%'")
            elif kind == "video":
                clauses.append("o.mime_type LIKE 'video/%'")
            elif kind == "audio":
                clauses.append("o.mime_type LIKE 'audio/%'")
            elif kind == "document":
                clauses.append(
                    "(o.mime_type LIKE 'text/%' "
                    "OR o.mime_type IN ('application/pdf', 'application/msword', 'application/rtf', "
                    "'application/json', 'application/xml', 'application/epub+zip') "
                    "OR o.mime_type LIKE 'application/vnd.%')"
                )
            else:
                raise ValueError(f"Unsupported type: operator value {op_val!r}")
            return

        if op_key == "mime":
            escaped = op_val.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clean_mime = escaped.replace("*", "%")
            clauses.append("LOWER(o.mime_type) LIKE ? ESCAPE '\\'")
            params.append(clean_mime)
            return

        if op_key == "class":
            clauses.append("UPPER(o.storage_class) = ?")
            params.append(op_val.strip().upper())
            return

        if op_key == "ext":
            clean_ext = op_val.strip().lower().lstrip(".").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("LOWER(o.object_key) LIKE ? ESCAPE '\\'")
            params.append(f"%.{clean_ext}")
            return

        if op_key == "sha":
            clean_sha = op_val.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("LOWER(o.sha256) LIKE ? ESCAPE '\\'")
            params.append(f"{clean_sha}%")
            return

        if op_key == "size":
            cmp_op, size_bytes = _parse_size_expr(op_val)
            clauses.append(f"o.size_bytes {cmp_op} ?")
            params.append(size_bytes)
            return

        if op_key == "modified":
            op_raw, delta = _parse_duration_expr(op_val, "modified")
            cutoff = (now_dt - delta).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            if op_raw in (">", ">="):
                clauses.append("o.updated_at < ?")
            else:
                clauses.append("o.updated_at >= ?")
            params.append(cutoff)
            return

        if op_key == "expires":
            op_raw, delta = _parse_duration_expr(op_val, "expires")
            horizon = (now_dt + delta).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            if op_raw in (">", ">="):
                clauses.append("o.expires_at IS NOT NULL AND o.expires_at >= ?")
            else:
                clauses.append("o.expires_at IS NOT NULL AND o.expires_at <= ?")
            params.append(horizon)
            return

        if op_key == "tag":
            clean_tag = op_val.strip().lower()
            if not clean_tag:
                raise ValueError("tag: operator cannot be empty")
            clauses.append(
                "EXISTS (SELECT 1 FROM object_tags ot "
                "WHERE ot.workspace_id = o.workspace_id AND ot.object_id = o.id AND ot.tag = ?)"
            )
            params.append(clean_tag)
            return

        if op_key == "provider":
            clean_provider = op_val.strip().lower()
            if not clean_provider:
                raise ValueError("provider: operator cannot be empty")
            clauses.append(
                "EXISTS (SELECT 1 FROM object_locations ol "
                "JOIN storage_providers sp ON sp.id = ol.provider_id "
                "WHERE ol.object_id = o.id AND ol.version_id = o.current_version_id "
                "AND ol.status = 'active' AND sp.workspace_id = o.workspace_id "
                "AND (LOWER(sp.kind) = ? OR LOWER(sp.name) = ? OR sp.id = ?))"
            )
            params.extend([clean_provider, clean_provider, op_val.strip()])
            return

        if op_key == "is":
            flag = op_val.strip().lower()
            if flag == "duplicate":
                clauses.append(
                    "o.sha256 != '' AND o.sha256 IN ("
                    "SELECT sha256 FROM objects "
                    "WHERE workspace_id = ? AND is_deleted = 0 "
                    "AND (expires_at IS NULL OR expires_at > ?) AND sha256 != '' "
                    "GROUP BY sha256 HAVING COUNT(*) > 1)"
                )
                params.extend([workspace_id, now_iso])
            elif flag == "shared":
                clauses.append(
                    "(EXISTS (SELECT 1 FROM share_links sl "
                    "WHERE sl.workspace_id = o.workspace_id AND sl.object_id = o.id "
                    "AND sl.revoked_at IS NULL AND (sl.expires_at IS NULL OR sl.expires_at > ?)) "
                    "OR EXISTS (SELECT 1 FROM collection_items ci "
                    "JOIN collections c ON c.id = ci.collection_id "
                    "WHERE ci.object_id = o.id AND c.workspace_id = o.workspace_id "
                    "AND c.share_token_hash IS NOT NULL "
                    "AND (c.share_expires_at IS NULL OR c.share_expires_at > ?)))"
                )
                params.extend([now_iso, now_iso])
            else:
                raise ValueError(f"Unsupported is: operator value {op_val!r}")
