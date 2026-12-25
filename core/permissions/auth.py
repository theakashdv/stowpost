"""Authentication, RBAC, API keys, signed URLs, and at-rest secret sealing."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from core.config import StowpostConfig
from core.metadata.db import Database, utcnow_iso

_HASHER = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=1)


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long")
    return _HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _HASHER.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class SecretBox:
    """Encrypts sensitive provider credentials at rest without storing plaintext."""

    def __init__(self, config: StowpostConfig) -> None:
        self.key_file = config.secrets_root / "master.key"
        raw_key = config.master_key
        if raw_key:
            key_bytes = self._derive_fernet_key(raw_key)
        elif self.key_file.exists():
            key_bytes = self.key_file.read_bytes().strip()
        else:
            self.key_file.parent.mkdir(parents=True, exist_ok=True)
            key_bytes = Fernet.generate_key()
            self.key_file.write_bytes(key_bytes)
            if os.name != "nt":
                os.chmod(self.key_file, 0o600)
        self._fernet = Fernet(key_bytes)
        self._signing_key = hashlib.sha256(key_bytes + b":url-signing").digest()

    @staticmethod
    def _derive_fernet_key(secret: str) -> bytes:
        digest = hashlib.sha256(secret.encode("utf-8")).digest()
        return base64.urlsafe_b64encode(digest)

    def seal(self, payload: dict[str, object]) -> str:
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return self._fernet.encrypt(raw).decode("ascii")

    def unseal(self, token: str) -> dict[str, object]:
        try:
            raw = self._fernet.decrypt(token.encode("ascii"))
            return json.loads(raw.decode("utf-8"))
        except (InvalidToken, json.JSONDecodeError) as exc:
            raise ValueError("Unable to decrypt stored secret material") from exc

    def sign_token(self, resource_type: str, resource_id: str, action: str, expires_in_seconds: int) -> tuple[str, int]:
        exp = int(datetime.now(timezone.utc).timestamp()) + max(1, expires_in_seconds)
        msg = f"{resource_type}:{resource_id}:{action}:{exp}".encode("utf-8")
        sig = hmac.new(self._signing_key, msg, hashlib.sha256).hexdigest()
        return f"{exp}.{sig}", exp

    def verify_token(self, token: str, resource_type: str, resource_id: str, action: str) -> bool:
        try:
            exp_str, sig = token.split(".", 1)
            exp = int(exp_str)
        except ValueError:
            return False
        if int(datetime.now(timezone.utc).timestamp()) > exp:
            return False
        msg = f"{resource_type}:{resource_id}:{action}:{exp}".encode("utf-8")
        expected = hmac.new(self._signing_key, msg, hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)


@dataclass(slots=True)
class Actor:
    user_id: str | None
    workspace_id: str
    role: str
    scopes: list[str]
    auth_kind: str  # 'session' | 'api_key' | 'signed_url'
    email: str | None = None

    def has_scope(self, scope: str) -> bool:
        return "*" in self.scopes or scope in self.scopes


class AuthService:
    """User, session, API key, and workspace authorization operations."""

    def __init__(self, db: Database, secrets_box: SecretBox) -> None:
        self.db = db
        self.secrets = secrets_box

    def needs_setup(self) -> bool:
        with self.db.read() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
            return int(row["cnt"]) == 0

    def create_user(
        self,
        *,
        email: str,
        display_name: str,
        password: str,
        role: str = "admin",
        workspace_name: str = "Default Workspace",
        workspace_id: str | None = None,
        quota_bytes: int = 100 * 1024 * 1024 * 1024,
        local_storage_root: Path | None = None,
    ) -> dict[str, object]:
        normalized_email = email.strip().lower()
        if "@" not in normalized_email:
            raise ValueError("Valid email address is required")
        pw_hash = hash_password(password)
        now = utcnow_iso()
        user_id = str(uuid.uuid4())
        ws_id = workspace_id or str(uuid.uuid4())
        ws_slug = f"ws-{uuid.uuid4().hex[:8]}"

        with self.db.transaction() as conn:
            existing = conn.execute("SELECT id FROM users WHERE email = ?", (normalized_email,)).fetchone()
            if existing:
                raise ValueError("An account with that email already exists")

            conn.execute(
                """
                INSERT INTO users (id, email, display_name, password_hash, role, is_active, mfa_enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, 0, ?, ?)
                """,
                (user_id, normalized_email, display_name.strip() or normalized_email, pw_hash, role, now, now),
            )
            if workspace_id is not None:
                ws_exists = conn.execute("SELECT id FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
                if not ws_exists:
                    raise ValueError(f"Workspace {workspace_id} not found")
                member_role = "admin" if role == "admin" else ("viewer" if role == "viewer" else "editor")
                conn.execute(
                    """
                    INSERT INTO workspace_members (workspace_id, user_id, role, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (ws_id, user_id, member_role, now),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO workspaces (id, slug, name, quota_bytes, used_bytes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 0, ?, ?)
                    """,
                    (ws_id, ws_slug, workspace_name.strip() or "Default Workspace", quota_bytes, now, now),
                )
                conn.execute(
                    """
                    INSERT INTO workspace_members (workspace_id, user_id, role, created_at)
                    VALUES (?, ?, 'owner', ?)
                    """,
                    (ws_id, user_id, now),
                )
            if local_storage_root is not None:
                from core.storage.base import ProviderCapabilities
                from providers.local.provider import LocalStorageProvider

                provider_id = str(uuid.uuid4())
                ws_storage = (local_storage_root / ws_id).resolve()
                ws_storage.mkdir(parents=True, exist_ok=True)
                caps = LocalStorageProvider.CAPABILITIES.to_dict()
                conn.execute(
                    """
                    INSERT INTO storage_providers
                    (id, workspace_id, name, kind, storage_class_default, config_json, encrypted_secrets, capabilities_json, is_enabled, health_status, created_at, updated_at)
                    VALUES (?, ?, 'local-default', 'local', 'WARM', ?, NULL, ?, 1, 'healthy', ?, ?)
                    """,
                    (
                        provider_id,
                        ws_id,
                        json.dumps({"root_dir": str(ws_storage)}),
                        json.dumps(caps),
                        now,
                        now,
                    ),
                )

        return {"user_id": user_id, "email": normalized_email, "workspace_id": ws_id, "role": role}

    def authenticate_password(self, email: str, password: str, user_agent: str = "") -> tuple[str, dict[str, object]]:
        normalized_email = email.strip().lower()
        with self.db.read() as conn:
            user = conn.execute(
                "SELECT id, email, display_name, password_hash, role, is_active FROM users WHERE email = ?",
                (normalized_email,),
            ).fetchone()
            if not user or not user["is_active"] or not verify_password(password, user["password_hash"]):
                raise PermissionError("Invalid email or password")

            member = conn.execute(
                "SELECT workspace_id, role FROM workspace_members WHERE user_id = ? ORDER BY created_at ASC LIMIT 1",
                (user["id"],),
            ).fetchone()
            if not member:
                raise PermissionError("User has no workspace membership")

        raw_token = f"sp_sess_{secrets.token_urlsafe(32)}"
        token_hash = sha256_hex(raw_token)
        session_id = str(uuid.uuid4())
        now = utcnow_iso()
        expires_at = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sessions (id, user_id, token_hash, expires_at, revoked_at, user_agent, created_at)
                VALUES (?, ?, ?, ?, NULL, ?, ?)
                """,
                (session_id, user["id"], token_hash, expires_at, user_agent[:255], now),
            )

        return raw_token, {
            "session_id": session_id,
            "user_id": user["id"],
            "email": user["email"],
            "display_name": user["display_name"],
            "role": user["role"],
            "workspace_id": member["workspace_id"],
            "expires_at": expires_at,
        }

    def revoke_session(self, raw_token: str) -> None:
        token_hash = sha256_hex(raw_token)
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                (utcnow_iso(), token_hash),
            )

    def create_api_key(
        self,
        *,
        workspace_id: str,
        user_id: str,
        name: str,
        scopes: list[str],
        expires_in_days: int | None = None,
    ) -> dict[str, object]:
        prefix = secrets.token_hex(4)
        secret = secrets.token_urlsafe(24)
        raw_key = f"sp_live_{prefix}_{secret}"
        key_hash = sha256_hex(raw_key)
        key_id = str(uuid.uuid4())
        now = utcnow_iso()
        expires_at = (
            (datetime.now(timezone.utc) + timedelta(days=expires_in_days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            if expires_in_days
            else None
        )
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO api_keys (id, workspace_id, user_id, name, key_prefix, key_hash, scopes_json, expires_at, revoked_at, last_used_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
                """,
                (key_id, workspace_id, user_id, name.strip(), prefix, key_hash, json.dumps(scopes), expires_at, now),
            )
        return {
            "id": key_id,
            "name": name.strip(),
            "key_prefix": prefix,
            "api_key": raw_key,
            "scopes": scopes,
            "expires_at": expires_at,
            "created_at": now,
        }

    def resolve_session_token(self, raw_token: str) -> Actor | None:
        token_hash = sha256_hex(raw_token)
        now = utcnow_iso()
        with self.db.read() as conn:
            row = conn.execute(
                """
                SELECT s.user_id, s.expires_at, s.revoked_at, u.email, u.role, u.is_active, wm.workspace_id
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                JOIN workspace_members wm ON wm.user_id = u.id
                WHERE s.token_hash = ?
                ORDER BY wm.created_at ASC
                LIMIT 1
                """,
                (token_hash,),
            ).fetchone()
        if not row or not row["is_active"] or row["revoked_at"] is not None or row["expires_at"] < now:
            return None
        return Actor(
            user_id=row["user_id"],
            workspace_id=row["workspace_id"],
            role=row["role"],
            scopes=["*"],
            auth_kind="session",
            email=row["email"],
        )

    def resolve_api_key(self, raw_key: str) -> Actor | None:
        key_hash = sha256_hex(raw_key)
        now = utcnow_iso()
        with self.db.read() as conn:
            row = conn.execute(
                """
                SELECT ak.id, ak.workspace_id, ak.user_id, ak.scopes_json, ak.expires_at, ak.revoked_at, u.role, u.email, u.is_active
                FROM api_keys ak
                JOIN users u ON u.id = ak.user_id
                WHERE ak.key_hash = ?
                """,
                (key_hash,),
            ).fetchone()
        if not row or not row["is_active"] or row["revoked_at"] is not None:
            return None
        if row["expires_at"] is not None and row["expires_at"] < now:
            return None
        with self.db.transaction() as conn:
            conn.execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (now, row["id"]))
        return Actor(
            user_id=row["user_id"],
            workspace_id=row["workspace_id"],
            role=row["role"],
            scopes=json.loads(row["scopes_json"]),
            auth_kind="api_key",
            email=row["email"],
        )
