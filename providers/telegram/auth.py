"""Server-side interactive Telegram MTProto authentication and dialog discovery."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Any

from core.storage.base import ProviderRateLimitError, ProviderUnavailableError
from providers.telegram.provider import normalize_phone_number, parse_flood_wait_seconds

CHALLENGE_TTL_SECONDS = 900  # 15 minutes


def _import_telethon():
    try:
        from telethon import TelegramClient, errors  # type: ignore
        from telethon.sessions import StringSession  # type: ignore
        return TelegramClient, StringSession, errors
    except ImportError as exc:
        raise ProviderUnavailableError(
            "Optional 'telethon' package is not installed (`pip install telethon`)."
        ) from exc


def format_marked_peer_id(dialog: Any) -> str:
    """Return canonical Telethon marked dialog ID (e.g. -1005754293758 for channels)."""
    return str(getattr(dialog, "id", ""))


async def collect_dialogs(client: Any, limit: int = 100) -> list[dict[str, object]]:
    """Collect user's Saved Messages and channels/groups cleanly for channel selection."""
    me = await client.get_me()
    items: list[dict[str, object]] = [
        {
            "peer_id": "me",
            "title": f"Saved Messages ({getattr(me, 'username', None) or getattr(me, 'first_name', None) or 'me'})",
            "kind": "saved_messages",
            "username": getattr(me, "username", None),
        }
    ]
    seen = {"me"}
    async for d in client.iter_dialogs(limit=limit):
        peer_id = format_marked_peer_id(d)
        if not peer_id or peer_id in seen:
            continue
        is_channel = bool(getattr(d, "is_channel", False))
        is_group = bool(getattr(d, "is_group", False))
        if not (is_channel or is_group):
            continue
        seen.add(peer_id)
        entity = getattr(d, "entity", None)
        items.append(
            {
                "peer_id": peer_id,
                "title": str(getattr(d, "name", "") or getattr(entity, "title", "") or peer_id),
                "kind": "channel" if is_channel and not bool(getattr(entity, "megagroup", False)) else "group",
                "username": getattr(entity, "username", None),
            }
        )
    return items


@dataclass
class _AuthChallenge:
    challenge_id: str
    api_id: int
    api_hash: str
    phone: str
    phone_code_hash: str
    temp_session: str
    expires_at: float
    authorized: bool = False
    session_string: str = ""
    password_required: bool = False


class TelegramAuthManager:
    """Manages ephemeral server-side OTP/2FA login challenges without leaking secrets to browsers."""

    def __init__(self, ttl_seconds: int = CHALLENGE_TTL_SECONDS) -> None:
        self.ttl_seconds = ttl_seconds
        self._challenges: dict[str, _AuthChallenge] = {}

    def _prune(self) -> None:
        now = time.monotonic()
        expired = [k for k, v in self._challenges.items() if v.expires_at <= now]
        for k in expired:
            self._challenges.pop(k, None)

    async def start_auth(self, *, api_id: int, api_hash: str, phone: str) -> dict[str, object]:
        self._prune()
        clean_phone = normalize_phone_number(phone)
        if api_id <= 0 or not api_hash.strip():
            raise ValueError("Valid Telegram api_id and api_hash from my.telegram.org are required.")

        TelegramClient, StringSession, tg_errors = _import_telethon()
        client = TelegramClient(StringSession(), int(api_id), api_hash.strip())
        try:
            await client.connect()
            sent = await client.send_code_request(clean_phone)
            challenge_id = secrets.token_urlsafe(24)
            self._challenges[challenge_id] = _AuthChallenge(
                challenge_id=challenge_id,
                api_id=int(api_id),
                api_hash=api_hash.strip(),
                phone=clean_phone,
                phone_code_hash=sent.phone_code_hash,
                temp_session=client.session.save(),
                expires_at=time.monotonic() + self.ttl_seconds,
            )
            return {
                "challenge_id": challenge_id,
                "phone": clean_phone,
                "code_type": sent.type.__class__.__name__,
                "timeout_seconds": getattr(sent, "timeout", None),
            }
        except tg_errors.FloodWaitError as exc:
            raise ProviderRateLimitError(f"Telegram FLOOD_WAIT ({exc.seconds}s)", exc.seconds) from exc
        except (tg_errors.ApiIdInvalidError, tg_errors.PhoneNumberInvalidError) as exc:
            raise ValueError(f"Telegram rejected credentials/phone: {exc.__class__.__name__}") from exc
        except Exception as exc:
            wait = parse_flood_wait_seconds(str(exc))
            if wait:
                raise ProviderRateLimitError(f"Telegram FLOOD_WAIT ({wait}s)", wait) from exc
            raise ProviderUnavailableError(f"Failed to start Telegram login: {exc}") from exc
        finally:
            await client.disconnect()

    async def verify_auth(
        self, *, challenge_id: str, code: str | None = None, password: str | None = None
    ) -> dict[str, object]:
        self._prune()
        ch = self._challenges.get(challenge_id)
        if not ch:
            raise ValueError("Telegram login session expired or not found; request a new login code.")

        TelegramClient, StringSession, tg_errors = _import_telethon()
        client = TelegramClient(StringSession(ch.temp_session), ch.api_id, ch.api_hash)
        try:
            await client.connect()
            if password and (ch.password_required or not code):
                await client.sign_in(password=password)
            else:
                if not code or not code.strip():
                    raise ValueError("Enter the Telegram verification code.")
                clean_code = "".join(c for c in code.strip() if c.isdigit())
                try:
                    await client.sign_in(phone=ch.phone, code=clean_code, phone_code_hash=ch.phone_code_hash)
                except tg_errors.SessionPasswordNeededError:
                    ch.password_required = True
                    ch.temp_session = client.session.save()
                    return {
                        "status": "password_required",
                        "challenge_id": challenge_id,
                        "detail": "Two-step verification password required.",
                    }

            if not await client.is_user_authorized():
                raise ValueError("Telegram authentication did not complete.")

            ch.authorized = True
            ch.password_required = False
            ch.session_string = client.session.save()
            me = await client.get_me()
            dialogs = await collect_dialogs(client)
            return {
                "status": "authorized",
                "challenge_id": challenge_id,
                "user": {
                    "id": str(getattr(me, "id", "")),
                    "username": getattr(me, "username", None),
                    "first_name": getattr(me, "first_name", None),
                    "phone": ch.phone,
                },
                "dialogs": dialogs,
            }
        except tg_errors.FloodWaitError as exc:
            raise ProviderRateLimitError(f"Telegram FLOOD_WAIT ({exc.seconds}s)", exc.seconds) from exc
        except (tg_errors.PhoneCodeInvalidError, tg_errors.PhoneCodeExpiredError, tg_errors.PasswordHashInvalidError) as exc:
            raise ValueError(f"Telegram verification failed: {exc.__class__.__name__}") from exc
        except ValueError:
            raise
        except Exception as exc:
            wait = parse_flood_wait_seconds(str(exc))
            if wait:
                raise ProviderRateLimitError(f"Telegram FLOOD_WAIT ({wait}s)", wait) from exc
            raise ProviderUnavailableError(f"Telegram sign-in failed: {exc}") from exc
        finally:
            await client.disconnect()

    def consume_authorized(self, challenge_id: str) -> tuple[int, str, str, str]:
        self._prune()
        ch = self._challenges.get(challenge_id)
        if not ch or not ch.authorized or not ch.session_string:
            raise ValueError("Telegram OTP verification is incomplete or expired.")
        self._challenges.pop(challenge_id, None)
        return ch.api_id, ch.api_hash, ch.phone, ch.session_string

    async def list_provider_dialogs(self, *, api_id: int, api_hash: str, session_string: str) -> list[dict[str, object]]:
        TelegramClient, StringSession, tg_errors = _import_telethon()
        client = TelegramClient(StringSession(session_string), int(api_id), api_hash)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                raise ProviderUnavailableError("Telegram session is no longer authorized.")
            return await collect_dialogs(client)
        except tg_errors.FloodWaitError as exc:
            raise ProviderRateLimitError(f"Telegram FLOOD_WAIT ({exc.seconds}s)", exc.seconds) from exc
        except ProviderUnavailableError:
            raise
        except Exception as exc:
            raise ProviderUnavailableError(f"Failed to list Telegram channels: {exc}") from exc
        finally:
            await client.disconnect()
