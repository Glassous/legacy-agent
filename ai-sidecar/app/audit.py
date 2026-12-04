"""Append-only audit trail for every agent action, tool call and guardrail decision."""

from __future__ import annotations

import json
import os
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from app.config import settings

OUTCOME_ALLOWED = "allowed"
OUTCOME_DENIED = "denied"
OUTCOME_ERROR = "error"


@dataclass
class AuditRecord:
    ts: float
    actor_id: int
    actor_name: str
    actor_role: str
    action: str
    outcome: str
    ticket_id: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": round(self.ts, 3),
            "actor_id": self.actor_id,
            "actor_name": self.actor_name,
            "actor_role": self.actor_role,
            "action": self.action,
            "outcome": self.outcome,
            "ticket_id": self.ticket_id,
            "detail": self.detail,
        }


class AuditLog:
    """In-memory ring buffer plus best-effort JSONL file persistence."""

    def __init__(self, path: str | None = None, memory_limit: int | None = None) -> None:
        self.path = path if path is not None else settings.audit_log_path
        self.memory_limit = memory_limit if memory_limit is not None else settings.audit_memory_limit
        self._records: deque[AuditRecord] = deque(maxlen=self.memory_limit)

    def record(
        self,
        *,
        actor_id: int,
        actor_name: str,
        actor_role: str,
        action: str,
        outcome: str,
        ticket_id: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> AuditRecord:
        rec = AuditRecord(
            ts=time.time(),
            actor_id=actor_id,
            actor_name=actor_name,
            actor_role=actor_role,
            action=action,
            outcome=outcome,
            ticket_id=ticket_id,
            detail=detail or {},
        )
        self._records.append(rec)
        self._persist(rec)
        return rec

    def _persist(self, rec: AuditRecord) -> None:
        if not self.path:
            return
        try:
            directory = os.path.dirname(self.path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")
        except OSError:
            # Audit persistence must never break the request path.
            pass

    def query(
        self,
        *,
        actor_id: int | None = None,
        ticket_id: int | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        items = list(self._records)
        if actor_id is not None:
            items = [r for r in items if r.actor_id == actor_id]
        if ticket_id is not None:
            items = [r for r in items if r.ticket_id == ticket_id]
        return [r.to_dict() for r in items[-max(1, min(limit, 200)):]]

    def reset(self) -> None:
        self._records.clear()


audit_log = AuditLog()
