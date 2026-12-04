"""Pending write actions: every state-changing operation proposed by the agent must be
confirmed by the human in the UI before it is executed against GLPI."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.config import settings


@dataclass
class PendingAction:
    action_id: str
    tool: str
    args: dict[str, Any]
    ticket_id: int | None
    actor_id: int
    actor_name: str
    summary: str
    risk: str = "write"
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "tool": self.tool,
            "args": self.args,
            "ticket_id": self.ticket_id,
            "actor_id": self.actor_id,
            "actor_name": self.actor_name,
            "summary": self.summary,
            "risk": self.risk,
            "expires_at": self.expires_at,
        }


class ActionStore:
    def __init__(self, ttl_seconds: int | None = None) -> None:
        self.ttl_seconds = ttl_seconds if ttl_seconds is not None else settings.action_ttl_seconds
        self._actions: dict[str, PendingAction] = {}

    def create(
        self,
        *,
        tool: str,
        args: dict[str, Any],
        ticket_id: int | None,
        actor_id: int,
        actor_name: str,
        summary: str,
        risk: str = "write",
    ) -> PendingAction:
        self.purge_expired()
        now = time.time()
        action = PendingAction(
            action_id=uuid.uuid4().hex[:16],
            tool=tool,
            args=args,
            ticket_id=ticket_id,
            actor_id=actor_id,
            actor_name=actor_name,
            summary=summary,
            risk=risk,
            created_at=now,
            expires_at=now + self.ttl_seconds,
        )
        self._actions[action.action_id] = action
        return action

    def get(self, action_id: str) -> PendingAction | None:
        self.purge_expired()
        return self._actions.get(action_id)

    def pop(self, action_id: str) -> PendingAction | None:
        self.purge_expired()
        return self._actions.pop(action_id, None)

    def list_for_user(self, actor_id: int) -> list[PendingAction]:
        self.purge_expired()
        return [a for a in self._actions.values() if a.actor_id == actor_id]

    def purge_expired(self, now: float | None = None) -> None:
        ts = now if now is not None else time.time()
        for action_id in [aid for aid, a in self._actions.items() if a.expires_at <= ts]:
            self._actions.pop(action_id, None)

    def reset(self) -> None:
        self._actions.clear()


action_store = ActionStore()
