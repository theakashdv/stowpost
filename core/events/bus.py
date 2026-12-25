"""Authenticated workspace-isolated event bus for STOWPOST Console SSE & polling fallback."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from typing import Any, AsyncIterator

from core.metadata.db import utcnow_iso


@dataclass(frozen=True, slots=True)
class WorkspaceEvent:
    id: int
    workspace_id: str
    event_type: str
    resource_type: str
    resource_id: str
    summary: str
    detail: dict[str, Any]
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "workspace_id": self.workspace_id,
            "event_type": self.event_type,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "summary": self.summary,
            "detail": self.detail,
            "created_at": self.created_at,
        }


class WorkspaceEventBus:
    """In-process bounded ring buffer + subscriber fan-out keyed by workspace_id."""

    def __init__(self, max_history_per_workspace: int = 300) -> None:
        self._max_history = max(50, max_history_per_workspace)
        self._seq = 0
        self._history: dict[str, deque[WorkspaceEvent]] = {}
        self._subscribers: dict[str, set[asyncio.Queue[WorkspaceEvent]]] = {}

    def publish(
        self,
        workspace_id: str,
        event_type: str,
        resource_type: str,
        resource_id: str,
        summary: str,
        detail: dict[str, Any] | None = None,
    ) -> WorkspaceEvent:
        self._seq += 1
        evt = WorkspaceEvent(
            id=self._seq,
            workspace_id=workspace_id,
            event_type=event_type,
            resource_type=resource_type,
            resource_id=resource_id,
            summary=summary,
            detail=dict(detail or {}),
            created_at=utcnow_iso(),
        )
        ring = self._history.get(workspace_id)
        if ring is None:
            ring = deque(maxlen=self._max_history)
            self._history[workspace_id] = ring
        ring.append(evt)

        for q in list(self._subscribers.get(workspace_id, set())):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(evt)
            except asyncio.QueueFull:
                pass
        return evt

    def history(self, workspace_id: str, *, since_id: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        ring = self._history.get(workspace_id)
        if not ring:
            return []
        bounded = max(1, min(limit, self._max_history))
        items = [e.to_dict() for e in ring if e.id > since_id]
        return items[-bounded:]

    async def subscribe(
        self, workspace_id: str, *, last_event_id: int = 0, keepalive_sec: float = 15.0
    ) -> AsyncIterator[WorkspaceEvent | None]:
        queue: asyncio.Queue[WorkspaceEvent] = asyncio.Queue(maxsize=128)
        subs = self._subscribers.setdefault(workspace_id, set())
        subs.add(queue)
        try:
            # Replay missed events immediately after connecting
            if last_event_id > 0:
                for past in list(self._history.get(workspace_id, ())):
                    if past.id > last_event_id:
                        yield past
            while True:
                try:
                    evt = await asyncio.wait_for(queue.get(), timeout=keepalive_sec)
                    yield evt
                except asyncio.TimeoutError:
                    yield None
        finally:
            subs.discard(queue)
            if not subs:
                self._subscribers.pop(workspace_id, None)
