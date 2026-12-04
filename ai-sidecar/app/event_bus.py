from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentEvent:
    ticket_id: int
    graph: str
    step: str
    status: str  # running | waiting_hitl | completed | error
    message: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticket_id": self.ticket_id,
            "graph": self.graph,
            "step": self.step,
            "status": self.status,
            "message": self.message,
            "payload": self.payload,
        }


class TicketEventBus:
    """In-memory latest state + SSE broadcast queues per ticket."""

    def __init__(self) -> None:
        self._history: dict[int, list[dict[str, Any]]] = {}
        self._subscribers: dict[int, list[asyncio.Queue[dict[str, Any]]]] = {}
        self._pending_hitl: dict[str, dict[str, Any]] = {}

    def publish(self, event: AgentEvent) -> None:
        data = event.to_dict()
        hist = self._history.setdefault(event.ticket_id, [])
        hist.append(data)
        if len(hist) > 50:
            del hist[:-50]

        for q in self._subscribers.get(event.ticket_id, []):
            q.put_nowait(data)

    def set_pending_hitl(self, thread_id: str, ticket_id: int, card: dict[str, Any]) -> None:
        self._pending_hitl[thread_id] = {"ticket_id": ticket_id, **card}

    def get_pending_hitl(self, thread_id: str) -> dict[str, Any] | None:
        return self._pending_hitl.get(thread_id)

    def clear_pending_hitl(self, thread_id: str) -> None:
        self._pending_hitl.pop(thread_id, None)

    def get_ticket_state(self, ticket_id: int) -> dict[str, Any]:
        pending = [
            {"thread_id": tid, **info}
            for tid, info in self._pending_hitl.items()
            if info.get("ticket_id") == ticket_id
        ]
        return {
            "ticket_id": ticket_id,
            "events": self._history.get(ticket_id, []),
            "pending_hitl": pending,
        }

    def subscribe(self, ticket_id: int) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.setdefault(ticket_id, []).append(q)
        return q

    def unsubscribe(self, ticket_id: int, q: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(ticket_id, [])
        if q in subs:
            subs.remove(q)

    def reset(self) -> None:
        self._history.clear()
        self._pending_hitl.clear()


event_bus = TicketEventBus()
