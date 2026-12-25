"""FastAPI dependencies for authentication, RBAC, scope enforcement, and container access."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from core.permissions.auth import Actor
from server.api.state import AppContainer


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def optional_actor(request: Request, c: AppContainer = Depends(get_container)) -> Actor | None:
    api_key = request.headers.get("x-api-key")
    if api_key:
        actor = c.auth.resolve_api_key(api_key.strip())
        if not actor:
            raise HTTPException(status_code=401, detail="Invalid or expired API key")
        return actor

    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token.startswith("sp_live_"):
            actor = c.auth.resolve_api_key(token)
        else:
            actor = c.auth.resolve_session_token(token)
        if not actor:
            raise HTTPException(status_code=401, detail="Invalid or expired bearer token")
        return actor

    cookie_token = request.cookies.get("stowpost_session")
    if cookie_token:
        return c.auth.resolve_session_token(cookie_token)
    return None


def require_actor(actor: Actor | None = Depends(optional_actor)) -> Actor:
    if actor is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return actor


def require_writer(actor: Actor = Depends(require_actor)) -> Actor:
    if actor.role == "viewer":
        raise HTTPException(status_code=403, detail="Write permission denied for viewer role")
    return actor


def require_admin(actor: Actor = Depends(require_actor)) -> Actor:
    if actor.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator role required")
    return actor


def require_scope(scope: str, *, write: bool = False):
    """Dependency enforcing API key scope and RBAC write permissions."""

    def _checker(actor: Actor = Depends(require_actor)) -> Actor:
        if write and actor.role == "viewer":
            raise HTTPException(status_code=403, detail="Write permission denied for viewer role")
        if not actor.has_scope(scope):
            raise HTTPException(status_code=403, detail=f"Missing required scope: {scope}")
        return actor

    return _checker
