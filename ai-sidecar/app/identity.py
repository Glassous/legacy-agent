"""Signed identity, role/capability model and ticket-level access control.

The GLPI plugin is the only trusted identity source: it reads the logged-in GLPI
session, serialises it into the ``X-AI-Identity`` header and signs the request with
``X-AI-Signature``. The sidecar never trusts a user id supplied by the browser, and
every tool / endpoint re-checks capabilities against GLPI rights.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from typing import Any

from app.config import settings

ROLE_ADMIN = "admin"
ROLE_SUPERVISOR = "supervisor"
ROLE_TECHNICIAN = "technician"
ROLE_OBSERVER = "observer"
ROLE_SELF_SERVICE = "self_service"

# --- capabilities -------------------------------------------------------------
CAP_TICKET_READ_OWN = "ticket.read.own"
CAP_TICKET_READ_GROUP = "ticket.read.group"
CAP_TICKET_READ_ASSIGN = "ticket.read.assign"
CAP_TICKET_READ_ALL = "ticket.read.all"
CAP_TICKET_UPDATE = "ticket.update"
CAP_TICKET_CREATE = "ticket.create"
CAP_TICKET_ASSIGN = "ticket.assign"
CAP_TICKET_PRIORITY = "ticket.change_priority"
CAP_TICKET_PRIVATE_READ = "ticket.private.read"
CAP_TICKET_PRIVATE_WRITE = "ticket.private.write"
CAP_FOLLOWUP_PUBLIC_OWN = "followup.public.own"
CAP_KB_READ = "kb.read"
CAP_KB_WRITE = "kb.write"
CAP_CMDB_READ = "cmdb.read"
CAP_CMDB_READ_OWN = "cmdb.read.own"
CAP_AGENT_TRIGGER = "agent.trigger"
CAP_APPROVAL_DECIDE = "approval.decide"
CAP_OPS_REPORT = "ops.report"
CAP_AUDIT_READ = "audit.read"

RIGHTS_KEYS = (
    "ticket_read",
    "ticket_read_all",
    "ticket_read_group",
    "ticket_read_assign",
    "ticket_update",
    "ticket_create",
    "ticket_assign",
    "ticket_own",
    "ticket_change_priority",
    "ticket_readnote",
    "ticket_updatenote",
    "knowbase_read",
    "knowbase_update",
    "computer_read",
    "networking_read",
)


class IdentityError(Exception):
    """Raised when the signed identity cannot be trusted."""


class PermissionDenied(Exception):
    """Raised when an actor lacks the capability for an operation."""

    def __init__(self, message: str, *, capability: str = "", resource: str = "") -> None:
        super().__init__(message)
        self.capability = capability
        self.resource = resource


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def canonical_signature_payload(
    *, timestamp: str, method: str, path: str, body: bytes, identity_b64: str
) -> str:
    body_hash = hashlib.sha256(body or b"").hexdigest()
    return f"v1|{timestamp}|{method.upper()}|{path}|{body_hash}|{identity_b64}"


def sign_identity_payload(
    *, timestamp: str, method: str, path: str, body: bytes, identity_b64: str
) -> str:
    payload = canonical_signature_payload(
        timestamp=timestamp, method=method, path=path, body=body, identity_b64=identity_b64
    )
    return hmac.new(
        settings.identity_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def derive_role(profile: str, interface: str, rights: dict[str, bool]) -> str:
    """Map GLPI profile + rights flags to a sidecar role (least privilege default)."""
    name = (profile or "").strip().lower()
    if any(k in name for k in ("super-admin", "super admin", "超级管理员")):
        return ROLE_ADMIN
    if interface == "helpdesk" or any(k in name for k in ("self-service", "自助")):
        return ROLE_SELF_SERVICE
    if rights.get("ticket_assign"):
        return ROLE_SUPERVISOR
    if rights.get("ticket_update") and (
        rights.get("ticket_read_all")
        or rights.get("ticket_read_group")
        or rights.get("ticket_read_assign")
    ):
        return ROLE_TECHNICIAN
    if rights.get("ticket_read_all") or rights.get("ticket_read_group"):
        return ROLE_OBSERVER
    if any(k in name for k in ("admin", "管理员")) and rights.get("ticket_read_all"):
        return ROLE_ADMIN
    return ROLE_SELF_SERVICE


def build_capabilities(role: str, rights: dict[str, bool]) -> frozenset[str]:
    caps: set[str] = set()
    if rights.get("ticket_read") or rights.get("ticket_read_all"):
        caps.add(CAP_TICKET_READ_OWN)
    if rights.get("ticket_read_all"):
        caps.add(CAP_TICKET_READ_ALL)
    if rights.get("ticket_read_group"):
        caps.add(CAP_TICKET_READ_GROUP)
    if rights.get("ticket_read_assign"):
        caps.add(CAP_TICKET_READ_ASSIGN)
    if rights.get("ticket_update"):
        caps.add(CAP_TICKET_UPDATE)
    if rights.get("ticket_create"):
        caps.add(CAP_TICKET_CREATE)
    if rights.get("ticket_assign"):
        caps.add(CAP_TICKET_ASSIGN)
    if rights.get("ticket_change_priority"):
        caps.add(CAP_TICKET_PRIORITY)
    if rights.get("ticket_readnote"):
        caps.add(CAP_TICKET_PRIVATE_READ)
    if rights.get("ticket_updatenote"):
        caps.add(CAP_TICKET_PRIVATE_WRITE)
    if rights.get("knowbase_read"):
        caps.add(CAP_KB_READ)
    if rights.get("knowbase_update"):
        caps.add(CAP_KB_WRITE)
    if rights.get("computer_read") or rights.get("networking_read"):
        caps.add(CAP_CMDB_READ)

    # Sidecar-specific capabilities, derived from the role only.
    if role in (ROLE_TECHNICIAN, ROLE_SUPERVISOR, ROLE_ADMIN):
        caps.add(CAP_AGENT_TRIGGER)
    if role in (ROLE_SUPERVISOR, ROLE_ADMIN):
        caps |= {CAP_APPROVAL_DECIDE, CAP_OPS_REPORT, CAP_AUDIT_READ}
    if role == ROLE_SELF_SERVICE:
        caps |= {CAP_CMDB_READ_OWN, CAP_FOLLOWUP_PUBLIC_OWN}
    return frozenset(caps)


@dataclass(frozen=True)
class UserContext:
    user_id: int
    name: str
    realname: str
    profile: str
    interface: str
    role: str
    group_ids: tuple[int, ...]
    entity_id: int
    rights: dict[str, bool]
    capabilities: frozenset[str] = field(default_factory=frozenset)

    def has(self, capability: str) -> bool:
        return capability in self.capabilities

    def require(self, capability: str, resource: str = "") -> None:
        if capability not in self.capabilities:
            raise PermissionDenied(
                f"当前账号（{self.name} / {self.profile}）缺少权限：{capability}",
                capability=capability,
                resource=resource,
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "name": self.name,
            "realname": self.realname,
            "profile": self.profile,
            "interface": self.interface,
            "role": self.role,
            "group_ids": list(self.group_ids),
            "entity_id": self.entity_id,
            "rights": dict(self.rights),
            "capabilities": sorted(self.capabilities),
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "UserContext":
        rights = {k: bool(data.get("rights", {}).get(k)) for k in RIGHTS_KEYS}
        role = str(data.get("role") or derive_role(data.get("profile", ""), data.get("interface", ""), rights))
        caps = data.get("capabilities")
        capabilities = (
            frozenset(str(c) for c in caps)
            if isinstance(caps, list)
            else build_capabilities(role, rights)
        )
        return UserContext(
            user_id=int(data.get("user_id") or 0),
            name=str(data.get("name") or ""),
            realname=str(data.get("realname") or ""),
            profile=str(data.get("profile") or ""),
            interface=str(data.get("interface") or ""),
            role=role,
            group_ids=tuple(int(g) for g in data.get("group_ids") or []),
            entity_id=int(data.get("entity_id") or 0),
            rights=rights,
            capabilities=capabilities,
        )


def parse_identity(identity_b64: str) -> UserContext:
    try:
        raw = _b64url_decode(identity_b64)
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - malformed header
        raise IdentityError(f"身份头无法解析: {exc}") from exc
    if not isinstance(data, dict):
        raise IdentityError("身份头格式非法")
    try:
        user_id = int(data.get("user_id") or 0)
    except (TypeError, ValueError) as exc:
        raise IdentityError("身份头 user_id 非法") from exc
    if user_id <= 0:
        raise IdentityError("身份头缺少有效 user_id")

    rights = {k: bool(data.get("rights", {}).get(k)) for k in RIGHTS_KEYS}
    profile = str(data.get("profile") or "")
    interface = str(data.get("interface") or "")
    role = derive_role(profile, interface, rights)
    return UserContext(
        user_id=user_id,
        name=str(data.get("name") or ""),
        realname=str(data.get("realname") or ""),
        profile=profile,
        interface=interface,
        role=role,
        group_ids=tuple(int(g) for g in data.get("groups") or []),
        entity_id=int(data.get("entity_id") or 0),
        rights=rights,
        capabilities=build_capabilities(role, rights),
    )


def verify_identity(
    *,
    identity_b64: str | None,
    timestamp: str | None,
    signature: str | None,
    method: str,
    path: str,
    body: bytes,
    now: float | None = None,
) -> UserContext:
    """Verify the plugin signature and return the authenticated user context."""
    if not settings.identity_secret:
        raise IdentityError("sidecar 未配置 identity_secret，拒绝所有身份请求")
    if not identity_b64 or not timestamp or not signature:
        raise IdentityError("缺少身份签名头（X-AI-Identity / X-AI-Timestamp / X-AI-Signature）")

    try:
        ts_value = float(timestamp)
    except (TypeError, ValueError) as exc:
        raise IdentityError("时间戳非法") from exc
    skew = abs((now if now is not None else time.time()) - ts_value)
    if skew > settings.identity_max_skew_seconds:
        raise IdentityError("身份签名已过期或时钟偏差过大")

    expected = sign_identity_payload(
        timestamp=str(timestamp),
        method=method,
        path=path,
        body=body,
        identity_b64=identity_b64,
    )
    if not hmac.compare_digest(expected, str(signature)):
        raise IdentityError("身份签名校验失败")
    return parse_identity(identity_b64)


# --- ticket level access control ---------------------------------------------
@dataclass(frozen=True)
class TicketACL:
    ticket_id: int
    entity_id: int
    status: int
    type: int
    priority: int
    requester_ids: frozenset[int]
    assignee_user_ids: frozenset[int]
    assignee_group_ids: frozenset[int]
    observer_ids: frozenset[int]

    def is_requester(self, user: UserContext) -> bool:
        return user.user_id in self.requester_ids

    def is_assignee(self, user: UserContext) -> bool:
        return user.user_id in self.assignee_user_ids or bool(
            set(user.group_ids) & self.assignee_group_ids
        )


def _as_int(value: Any, default: int = 0) -> int:
    """Coerce GLPI values that may be dropdown-expanded strings (e.g. 'Root entity')."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def build_ticket_acl(
    ticket: dict[str, Any],
    ticket_users: list[dict[str, Any]],
    ticket_groups: list[dict[str, Any]],
) -> TicketACL:
    requesters: set[int] = set()
    assignees: set[int] = set()
    observers: set[int] = set()
    for row in ticket_users:
        uid = _as_int(row.get("users_id"))
        if uid <= 0:
            continue
        # GLPI Ticket_User type: 1 = requester, 2 = assigned, 3 = observer
        row_type = _as_int(row.get("type"))
        if row_type == 1:
            requesters.add(uid)
        elif row_type == 2:
            assignees.add(uid)
        elif row_type == 3:
            observers.add(uid)

    recipient = _as_int(ticket.get("users_id_recipient"))
    if recipient > 0:
        requesters.add(recipient)

    group_ids: set[int] = set()
    for row in ticket_groups:
        gid = _as_int(row.get("groups_id"))
        if gid <= 0:
            continue
        if _as_int(row.get("type")) == 2:
            group_ids.add(gid)

    return TicketACL(
        ticket_id=_as_int(ticket.get("id")),
        entity_id=_as_int(ticket.get("entities_id")),
        status=_as_int(ticket.get("status")),
        type=_as_int(ticket.get("type"), 1),
        priority=_as_int(ticket.get("priority"), 3),
        requester_ids=frozenset(requesters),
        assignee_user_ids=frozenset(assignees),
        assignee_group_ids=frozenset(group_ids),
        observer_ids=frozenset(observers),
    )


def can_read_ticket(user: UserContext, acl: TicketACL) -> bool:
    if user.has(CAP_TICKET_READ_ALL):
        return True
    if acl.is_requester(user) or user.user_id in acl.observer_ids:
        return user.has(CAP_TICKET_READ_OWN)
    if user.has(CAP_TICKET_READ_ASSIGN) and user.user_id in acl.assignee_user_ids:
        return True
    if user.has(CAP_TICKET_READ_GROUP) and (set(user.group_ids) & acl.assignee_group_ids):
        return True
    return False


def can_write_ticket(user: UserContext, acl: TicketACL) -> bool:
    if not user.has(CAP_TICKET_UPDATE):
        return False
    if user.has(CAP_TICKET_READ_ALL):
        return True
    if acl.is_requester(user):
        return True
    if user.has(CAP_TICKET_READ_ASSIGN) and user.user_id in acl.assignee_user_ids:
        return True
    if user.has(CAP_TICKET_READ_GROUP) and (set(user.group_ids) & acl.assignee_group_ids):
        return True
    return False


def can_read_private_notes(user: UserContext, acl: TicketACL) -> bool:
    return user.has(CAP_TICKET_PRIVATE_READ) and can_read_ticket(user, acl)


def can_add_public_followup(user: UserContext, acl: TicketACL) -> bool:
    if not can_read_ticket(user, acl):
        return False
    if user.has(CAP_TICKET_UPDATE):
        return can_write_ticket(user, acl)
    return user.has(CAP_FOLLOWUP_PUBLIC_OWN) and acl.is_requester(user)


def can_add_private_note(user: UserContext, acl: TicketACL) -> bool:
    return user.has(CAP_TICKET_PRIVATE_WRITE) and can_write_ticket(user, acl)


def can_assign_ticket(user: UserContext) -> bool:
    return user.has(CAP_TICKET_ASSIGN)


def can_change_priority(user: UserContext) -> bool:
    return user.has(CAP_TICKET_PRIORITY)
