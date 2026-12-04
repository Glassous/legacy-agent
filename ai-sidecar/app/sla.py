"""SLA computation shared by the copilot tools and the ops agents."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import settings

STATUS_LABELS: dict[int, str] = {
    1: "新建",
    2: "处理中(已分派)",
    3: "处理中(已计划)",
    4: "挂起等待",
    5: "已解决",
    6: "已关闭",
}
OPEN_STATUSES = (1, 2, 3, 4)
PRIORITY_LABELS: dict[int, str] = {1: "很低", 2: "低", 3: "中", 4: "高", 5: "紧急"}


def parse_glpi_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[: len(fmt) + 2].strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def sla_hours(priority: int) -> int:
    return int(settings.sla_hours_by_priority.get(int(priority or 3), 24))


def evaluate_sla(ticket: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """Return SLA deadline / remaining time / state for a ticket."""
    reference = now or datetime.now(timezone.utc)
    priority = int(ticket.get("priority") or 3)
    hours = sla_hours(priority)
    created = parse_glpi_datetime(ticket.get("date_creation") or ticket.get("date"))
    status = int(ticket.get("status") or 1)

    result: dict[str, Any] = {
        "ticket_id": int(ticket.get("id") or 0),
        "priority": priority,
        "priority_label": PRIORITY_LABELS.get(priority, str(priority)),
        "status": status,
        "status_label": STATUS_LABELS.get(status, str(status)),
        "sla_hours": hours,
        "created_at": created.isoformat() if created else None,
        "deadline": None,
        "remaining_hours": None,
        "state": "unknown",
    }
    if created is None:
        return result

    deadline = created + timedelta(hours=hours)
    remaining = (deadline - reference).total_seconds() / 3600.0
    result["deadline"] = deadline.isoformat()
    result["remaining_hours"] = round(remaining, 2)

    if status not in OPEN_STATUSES:
        result["state"] = "closed"
    elif remaining <= 0:
        result["state"] = "breached"
    elif remaining <= max(2.0, hours * 0.25):
        result["state"] = "at_risk"
    else:
        result["state"] = "ok"
    return result
