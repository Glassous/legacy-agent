"""Tool registry for the tool-calling agent.

Every tool declares the capability it needs; authorization is enforced here (never in
the prompt). Read tools filter their result set by the caller's ticket scope, and all
state-changing operations are exposed as ``propose_*`` tools that only create a
pending action which the human must confirm in the UI.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.actions import ActionStore
from app.audit import OUTCOME_ALLOWED, OUTCOME_DENIED, OUTCOME_ERROR, AuditLog
from app.event_bus import AgentEvent, TicketEventBus
from app.guardrails import redact_secrets, sanitize_text
from app.identity import (
    CAP_AGENT_TRIGGER,
    CAP_APPROVAL_DECIDE,
    CAP_AUDIT_READ,
    CAP_CMDB_READ,
    CAP_CMDB_READ_OWN,
    CAP_FOLLOWUP_PUBLIC_OWN,
    CAP_KB_READ,
    CAP_KB_WRITE,
    CAP_OPS_REPORT,
    CAP_TICKET_ASSIGN,
    CAP_TICKET_PRIORITY,
    CAP_TICKET_PRIVATE_READ,
    CAP_TICKET_PRIVATE_WRITE,
    CAP_TICKET_READ_OWN,
    CAP_TICKET_UPDATE,
    PermissionDenied,
    TicketACL,
    UserContext,
    build_ticket_acl,
    can_add_private_note,
    can_add_public_followup,
    can_read_private_notes,
    can_read_ticket,
    can_write_ticket,
)
from app.glpi_client import GLPIClient, strip_html
from app.graphs.ops_graph import collect_metrics
from app.knowledge import KnowledgeIndex
from app.policy import POLICY_CATALOG, evaluate_policy
from app.sla import STATUS_LABELS, evaluate_sla

ToolHandler = Callable[["ToolContext", dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass
class ToolContext:
    user: UserContext
    glpi: GLPIClient
    kb: KnowledgeIndex
    audit: AuditLog
    actions: ActionStore
    event_bus: TicketEventBus
    graphs: dict[str, Any] = field(default_factory=dict)
    current_ticket_id: int | None = None
    cache: dict[str, Any] = field(default_factory=dict)

    def audit_ok(self, action: str, ticket_id: int | None = None, **detail: Any) -> None:
        self.audit.record(
            actor_id=self.user.user_id,
            actor_name=self.user.name,
            actor_role=self.user.role,
            action=action,
            outcome=OUTCOME_ALLOWED,
            ticket_id=ticket_id,
            detail=detail,
        )

    def audit_denied(self, action: str, reason: str, ticket_id: int | None = None, **detail: Any) -> None:
        self.audit.record(
            actor_id=self.user.user_id,
            actor_name=self.user.name,
            actor_role=self.user.role,
            action=action,
            outcome=OUTCOME_DENIED,
            ticket_id=ticket_id,
            detail={"reason": reason, **detail},
        )


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler
    risk: str = "read"

    def to_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


# --- scope helpers ------------------------------------------------------------
async def load_ticket_acl(ctx: ToolContext, ticket_id: int) -> TicketACL:
    ticket = await ctx.glpi.get_ticket(ticket_id)
    users = await ctx.glpi.get_ticket_users(ticket_id)
    groups = await ctx.glpi.get_ticket_groups(ticket_id)
    return build_ticket_acl(ticket, users, groups)


async def require_ticket_read(ctx: ToolContext, ticket_id: int) -> TicketACL:
    acl = await load_ticket_acl(ctx, ticket_id)
    if not can_read_ticket(ctx.user, acl):
        ctx.audit_denied("ticket.read", "无权访问该工单", ticket_id)
        raise PermissionDenied(
            f"无权访问工单 #{ticket_id}（仅可访问本人提单或所属组工单）。",
            capability=CAP_TICKET_READ_OWN,
            resource=f"ticket:{ticket_id}",
        )
    return acl


async def load_scope(ctx: ToolContext) -> dict[int, TicketACL]:
    """Build ACLs for all tickets with three bulk GLPI calls."""
    if "scope" in ctx.cache:
        return ctx.cache["scope"]
    tickets = await ctx.glpi.list_items("Ticket", limit=200)
    users = await ctx.glpi.list_ticket_users(limit=500)
    groups = await ctx.glpi.list_ticket_groups(limit=500)

    users_by_ticket: dict[int, list[dict[str, Any]]] = {}
    for row in users:
        try:
            tid = int(row.get("tickets_id") or 0)
        except (TypeError, ValueError):
            continue
        users_by_ticket.setdefault(tid, []).append(row)

    groups_by_ticket: dict[int, list[dict[str, Any]]] = {}
    for row in groups:
        try:
            tid = int(row.get("tickets_id") or 0)
        except (TypeError, ValueError):
            continue
        groups_by_ticket.setdefault(tid, []).append(row)

    scope: dict[int, TicketACL] = {}
    for ticket in tickets:
        try:
            tid = int(ticket.get("id") or 0)
        except (TypeError, ValueError):
            continue
        if tid <= 0:
            continue
        scope[tid] = build_ticket_acl(
            ticket, users_by_ticket.get(tid, []), groups_by_ticket.get(tid, [])
        )
    ctx.cache["scope"] = scope
    ctx.cache["tickets"] = {int(t.get("id") or 0): t for t in tickets}
    return scope


async def readable_tickets(ctx: ToolContext) -> list[tuple[dict[str, Any], TicketACL]]:
    scope = await load_scope(ctx)
    tickets: dict[int, dict[str, Any]] = ctx.cache.get("tickets", {})
    return [
        (tickets[tid], acl)
        for tid, acl in scope.items()
        if tid in tickets and can_read_ticket(ctx.user, acl)
    ]


# --- read tools ---------------------------------------------------------------
async def tool_whoami(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ctx.audit_ok("tool.whoami")
    return {
        "identity": ctx.user.to_dict(),
        "note": "以上能力由 GLPI 权限实时推导，服务端强制校验，AI 无法自行扩大。",
    }


async def tool_list_tickets(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ctx.user.require(CAP_TICKET_READ_OWN, "ticket:list")
    limit = max(1, min(int(args.get("limit") or 10), 20))
    status = args.get("status")
    rows = await readable_tickets(ctx)
    if status is not None:
        rows = [(t, acl) for t, acl in rows if acl.status == int(status)]
    rows.sort(key=lambda item: int(item[0].get("id") or 0), reverse=True)
    ctx.audit_ok("tool.list_tickets", limit=limit, status=status)
    return {
        "total_visible": len(rows),
        "tickets": [
            {
                "id": acl.ticket_id,
                "name": str(t.get("name", "")),
                "status": acl.status,
                "status_label": STATUS_LABELS.get(acl.status, str(acl.status)),
                "priority": acl.priority,
                "type": acl.type,
                "date_creation": t.get("date_creation"),
                "is_requester": acl.is_requester(ctx.user),
                "is_assignee": acl.is_assignee(ctx.user),
            }
            for t, acl in rows[:limit]
        ],
    }


async def tool_get_ticket(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args.get("ticket_id") or ctx.current_ticket_id or 0)
    if ticket_id <= 0:
        raise PermissionDenied("缺少 ticket_id", capability="ticket.read", resource="ticket")
    acl = await require_ticket_read(ctx, ticket_id)
    ticket = await ctx.glpi.get_ticket(ticket_id)
    items = await ctx.glpi.get_ticket_items(ticket_id)
    ctx.audit_ok("tool.get_ticket", ticket_id)
    return {
        "id": ticket_id,
        "name": str(ticket.get("name", "")),
        "content": strip_html(str(ticket.get("content", ""))),
        "status": acl.status,
        "status_label": STATUS_LABELS.get(acl.status, str(acl.status)),
        "priority": acl.priority,
        "urgency": ticket.get("urgency"),
        "impact": ticket.get("impact"),
        "type": acl.type,
        "type_label": "事件" if acl.type == 1 else "请求",
        "category": ticket.get("itilcategories_id"),
        "assigned_group": ticket.get("_groups_id_assign") or ticket.get("groups_id_assign"),
        "date_creation": ticket.get("date_creation"),
        "linked_assets": [
            {
                "itemtype": i.get("itemtype"),
                "items_id": i.get("items_id"),
                "name": i.get("name"),
                "serial": i.get("serial"),
            }
            for i in items
        ],
        "sla": evaluate_sla(ticket),
    }


async def tool_get_ticket_timeline(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args.get("ticket_id") or ctx.current_ticket_id or 0)
    if ticket_id <= 0:
        raise PermissionDenied("缺少 ticket_id", capability="ticket.read", resource="ticket")
    acl = await require_ticket_read(ctx, ticket_id)
    allow_private = can_read_private_notes(ctx.user, acl)
    followups = await ctx.glpi.get_ticket_followups(ticket_id)
    solutions = await ctx.glpi.get_ticket_solutions(ticket_id)
    validations = await ctx.glpi.get_ticket_validations(ticket_id)

    timeline: list[dict[str, Any]] = []
    hidden_private = 0
    for row in followups:
        is_private = bool(int(row.get("is_private") or 0))
        if is_private and not allow_private:
            hidden_private += 1
            continue
        timeline.append(
            {
                "kind": "followup",
                "is_private": is_private,
                "date": row.get("date_creation") or row.get("date"),
                "author": row.get("users_id"),
                "content": strip_html(str(row.get("content", ""))),
            }
        )
    for row in solutions:
        timeline.append(
            {
                "kind": "solution",
                "date": row.get("date_creation") or row.get("date"),
                "author": row.get("users_id"),
                "content": strip_html(str(row.get("content", ""))),
            }
        )
    timeline.sort(key=lambda r: str(r.get("date") or ""))
    ctx.audit_ok("tool.get_ticket_timeline", ticket_id, private_visible=allow_private)
    return {
        "ticket_id": ticket_id,
        "timeline": timeline,
        "hidden_private_notes": hidden_private,
        "approvals": [
            {
                "id": v.get("id"),
                "status": v.get("status"),
                "comment_submission": strip_html(str(v.get("comment_submission", ""))),
                "comment_validation": strip_html(str(v.get("comment_validation", ""))),
            }
            for v in validations
        ],
    }


async def tool_search_knowledge_base(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ctx.user.require(CAP_KB_READ, "knowbase")
    query = sanitize_text(args.get("query"), max_chars=500)
    top_k = max(1, min(int(args.get("top_k") or 3), 5))
    await ctx.kb.sync(ctx.glpi)
    hits = ctx.kb.search_kb(query, top_k=top_k)
    ctx.audit_ok("tool.search_knowledge_base", query=query, hits=len(hits))
    return {"query": query, "hits": hits}


async def tool_search_cmdb_assets(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    query = sanitize_text(args.get("query"), max_chars=500)
    top_k = max(1, min(int(args.get("top_k") or 3), 5))
    await ctx.kb.sync(ctx.glpi)

    if ctx.user.has(CAP_CMDB_READ):
        hits = ctx.kb.search_cmdb(query, top_k=top_k)
        ctx.audit_ok("tool.search_cmdb_assets", query=query, scope="all", hits=len(hits))
        return {"query": query, "scope": "all", "hits": hits}

    if not ctx.user.has(CAP_CMDB_READ_OWN):
        ctx.audit_denied("tool.search_cmdb_assets", "缺少 CMDB 读取权限")
        raise PermissionDenied("当前账号无权检索 CMDB 资产。", capability=CAP_CMDB_READ)

    allowed: set[tuple[str, int]] = set()
    for ticket, acl in await readable_tickets(ctx):
        if not acl.is_requester(ctx.user):
            continue
        for item in await ctx.glpi.get_ticket_items(acl.ticket_id):
            try:
                allowed.add((str(item.get("itemtype")), int(item.get("items_id"))))
            except (TypeError, ValueError):
                continue
    hits = [
        h
        for h in ctx.kb.search_cmdb(query, top_k=top_k * 3)
        if (str(h.get("itemtype")), int(h.get("id") or 0)) in allowed
    ][:top_k]
    ctx.audit_ok("tool.search_cmdb_assets", query=query, scope="own", hits=len(hits))
    return {"query": query, "scope": "own_tickets_only", "hits": hits}


async def tool_find_similar_tickets(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ctx.user.require(CAP_TICKET_READ_OWN, "ticket:similar")
    query = sanitize_text(args.get("query"), max_chars=500)
    top_k = max(1, min(int(args.get("top_k") or 3), 5))
    await ctx.kb.sync(ctx.glpi)
    scope = await load_scope(ctx)
    hits = []
    for hit in ctx.kb.search_similar_tickets(query, top_k=top_k * 3):
        acl = scope.get(int(hit.get("id") or 0))
        if acl is None or not can_read_ticket(ctx.user, acl):
            continue
        hits.append(hit)
        if len(hits) >= top_k:
            break
    ctx.audit_ok("tool.find_similar_tickets", query=query, hits=len(hits))
    return {"query": query, "hits": hits}


async def tool_get_sla_status(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args.get("ticket_id") or ctx.current_ticket_id or 0)
    if ticket_id <= 0:
        raise PermissionDenied("缺少 ticket_id", capability="ticket.read", resource="ticket")
    await require_ticket_read(ctx, ticket_id)
    ticket = await ctx.glpi.get_ticket(ticket_id)
    ctx.audit_ok("tool.get_sla_status", ticket_id)
    return evaluate_sla(ticket)


async def tool_explain_compliance_policy(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ctx.user.require(CAP_TICKET_READ_OWN, "policy")
    title = sanitize_text(args.get("title"), max_chars=300)
    content = sanitize_text(args.get("content"), max_chars=2000)
    verdict, policy_ref, findings = evaluate_policy(title, content)
    await ctx.kb.sync(ctx.glpi)
    related = ctx.kb.search_kb(f"{title} {content}", top_k=2) if ctx.user.has(CAP_KB_READ) else []
    ctx.audit_ok("tool.explain_compliance_policy", verdict=verdict)
    return {
        "verdict": verdict,
        "policy_ref": policy_ref,
        "findings": findings,
        "related_sop": related,
        "policy_catalog": POLICY_CATALOG,
    }


async def tool_get_ops_report(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ctx.user.require(CAP_OPS_REPORT, "ops:report")
    metrics = await collect_metrics(ctx.glpi, ctx.kb)
    ctx.audit_ok("tool.get_ops_report")
    return metrics


async def tool_list_audit_records(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ctx.user.require(CAP_AUDIT_READ, "audit")
    limit = max(1, min(int(args.get("limit") or 20), 100))
    ticket_id = args.get("ticket_id")
    records = ctx.audit.query(
        ticket_id=int(ticket_id) if ticket_id else None, limit=limit
    )
    ctx.audit_ok("tool.list_audit_records", limit=limit)
    return {"records": records}


# --- proposal (write) tools ---------------------------------------------------
UPDATABLE_FIELDS: dict[str, str] = {
    "priority": CAP_TICKET_PRIORITY,
    "urgency": CAP_TICKET_PRIORITY,
    "impact": CAP_TICKET_PRIORITY,
    "itilcategories_id": CAP_TICKET_UPDATE,
    "_groups_id_assign": CAP_TICKET_ASSIGN,
    "status": CAP_TICKET_UPDATE,
    "name": CAP_TICKET_UPDATE,
    "content": CAP_TICKET_UPDATE,
}

AGENT_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    "triage": (CAP_TICKET_ASSIGN,),
    "diagnosis": (CAP_AGENT_TRIGGER, CAP_TICKET_PRIVATE_WRITE),
    "compliance": (CAP_AGENT_TRIGGER,),
    "distill": (CAP_KB_WRITE,),
    "supervisor": (CAP_AGENT_TRIGGER, CAP_TICKET_ASSIGN),
}


def _resolve_field_ids(ctx: ToolContext, fields: dict[str, Any]) -> dict[str, Any]:
    resolved: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in UPDATABLE_FIELDS:
            raise PermissionDenied(f"字段 {key} 不允许通过 AI 助手修改。", capability="ticket.update")
        if key in ("_groups_id_assign", "itilcategories_id") and isinstance(value, str):
            if not value.isdigit():
                lookup = (
                    ctx.kb.find_group_id(value)
                    if key == "_groups_id_assign"
                    else ctx.kb.find_category_id(value)
                )
                if not lookup:
                    raise PermissionDenied(f"未找到匹配的 {key}：{value}", capability="ticket.update")
                value = lookup
        resolved[key] = value
    return resolved


async def tool_propose_ticket_update(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args.get("ticket_id") or ctx.current_ticket_id or 0)
    if ticket_id <= 0:
        raise PermissionDenied("缺少 ticket_id", capability="ticket.update", resource="ticket")
    acl = await require_ticket_read(ctx, ticket_id)
    if not can_write_ticket(ctx.user, acl):
        ctx.audit_denied("tool.propose_ticket_update", "无工单写权限", ticket_id)
        raise PermissionDenied(f"无权修改工单 #{ticket_id}。", capability=CAP_TICKET_UPDATE)

    raw_fields = args.get("fields") or {}
    if not isinstance(raw_fields, dict) or not raw_fields:
        raise PermissionDenied("fields 不能为空", capability="ticket.update")
    await ctx.kb.sync(ctx.glpi)
    fields = _resolve_field_ids(ctx, raw_fields)
    for key in fields:
        capability = UPDATABLE_FIELDS[key]
        if not ctx.user.has(capability):
            ctx.audit_denied(
                "tool.propose_ticket_update", f"缺少字段权限 {capability}", ticket_id, field=key
            )
            raise PermissionDenied(
                f"当前账号无权修改字段 {key}（需要 {capability}）。", capability=capability
            )

    reason = sanitize_text(args.get("reason"), max_chars=300)
    action = ctx.actions.create(
        tool="propose_ticket_update",
        args={"ticket_id": ticket_id, "fields": fields, "reason": reason},
        ticket_id=ticket_id,
        actor_id=ctx.user.user_id,
        actor_name=ctx.user.name,
        summary=f"修改工单 #{ticket_id} 字段：{fields}（原因：{reason or '未填写'}）",
    )
    ctx.audit_ok("action.proposed", ticket_id, tool="propose_ticket_update", fields=fields)
    return {"status": "pending_confirmation", "action": action.to_public_dict()}


async def tool_propose_followup(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args.get("ticket_id") or ctx.current_ticket_id or 0)
    if ticket_id <= 0:
        raise PermissionDenied("缺少 ticket_id", capability="ticket.update", resource="ticket")
    acl = await require_ticket_read(ctx, ticket_id)
    is_private = bool(args.get("is_private"))
    content = sanitize_text(args.get("content"), max_chars=4000)
    if not content:
        raise PermissionDenied("跟进内容不能为空", capability="ticket.update")

    if is_private:
        if not can_add_private_note(ctx.user, acl):
            ctx.audit_denied("tool.propose_followup", "无私有笔记权限", ticket_id)
            raise PermissionDenied(
                "当前账号无权写入私有技术笔记。", capability=CAP_TICKET_PRIVATE_WRITE
            )
    elif not can_add_public_followup(ctx.user, acl):
        ctx.audit_denied("tool.propose_followup", "无公开跟进权限", ticket_id)
        raise PermissionDenied(
            "当前账号无权在该工单添加跟进。", capability=CAP_FOLLOWUP_PUBLIC_OWN
        )

    action = ctx.actions.create(
        tool="propose_followup",
        args={"ticket_id": ticket_id, "content": content, "is_private": is_private},
        ticket_id=ticket_id,
        actor_id=ctx.user.user_id,
        actor_name=ctx.user.name,
        summary=f"向工单 #{ticket_id} 添加{'私有笔记' if is_private else '公开跟进'}：{content[:60]}",
    )
    ctx.audit_ok(
        "action.proposed", ticket_id, tool="propose_followup", is_private=is_private
    )
    return {"status": "pending_confirmation", "action": action.to_public_dict()}


async def tool_propose_run_agent(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args.get("ticket_id") or ctx.current_ticket_id or 0)
    agent = str(args.get("agent") or "").strip()
    if ticket_id <= 0:
        raise PermissionDenied("缺少 ticket_id", capability=CAP_AGENT_TRIGGER, resource="ticket")
    if agent not in AGENT_REQUIREMENTS:
        raise PermissionDenied(f"不支持的 Agent：{agent}", capability=CAP_AGENT_TRIGGER)

    acl = await require_ticket_read(ctx, ticket_id)
    for capability in AGENT_REQUIREMENTS[agent]:
        if not ctx.user.has(capability):
            ctx.audit_denied(
                "tool.propose_run_agent", f"缺少 {capability}", ticket_id, agent=agent
            )
            raise PermissionDenied(
                f"当前账号无权触发 {agent} Agent（需要 {capability}）。", capability=capability
            )

    if agent == "distill" and acl.status not in (5, 6):
        raise PermissionDenied("仅已解决/已关闭工单可执行知识沉淀。", capability=CAP_KB_WRITE)
    if agent == "triage" and acl.status not in (1, 2):
        raise PermissionDenied("仅新建/已分派工单可执行语义分诊。", capability=CAP_TICKET_ASSIGN)
    if agent == "compliance" and acl.type != 2:
        validations = await ctx.glpi.get_ticket_validations(ticket_id)
        if not validations:
            raise PermissionDenied(
                "该工单非请求类型且无审批单，无需合规预审。", capability=CAP_AGENT_TRIGGER
            )

    action = ctx.actions.create(
        tool="propose_run_agent",
        args={"ticket_id": ticket_id, "agent": agent},
        ticket_id=ticket_id,
        actor_id=ctx.user.user_id,
        actor_name=ctx.user.name,
        summary=f"在工单 #{ticket_id} 上触发 {agent} Agent",
    )
    ctx.audit_ok("action.proposed", ticket_id, tool="propose_run_agent", agent=agent)
    return {"status": "pending_confirmation", "action": action.to_public_dict()}


async def tool_propose_decide_approval(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args.get("ticket_id") or ctx.current_ticket_id or 0)
    decision = str(args.get("decision") or "").strip().lower()
    comment = sanitize_text(args.get("comment"), max_chars=500)
    if ticket_id <= 0:
        raise PermissionDenied("缺少 ticket_id", capability=CAP_APPROVAL_DECIDE, resource="ticket")
    if decision not in ("approve", "reject"):
        raise PermissionDenied("decision 必须是 approve 或 reject", capability=CAP_APPROVAL_DECIDE)

    ctx.user.require(CAP_APPROVAL_DECIDE, f"ticket:{ticket_id}")
    await require_ticket_read(ctx, ticket_id)
    validations = await ctx.glpi.get_ticket_validations(ticket_id)
    if not any(int(v.get("status", 0)) in (1, 2) for v in validations):
        raise PermissionDenied("该工单没有待处理的审批单。", capability=CAP_APPROVAL_DECIDE)

    action = ctx.actions.create(
        tool="propose_decide_approval",
        args={"ticket_id": ticket_id, "decision": decision, "comment": comment},
        ticket_id=ticket_id,
        actor_id=ctx.user.user_id,
        actor_name=ctx.user.name,
        summary=f"{'批准' if decision == 'approve' else '驳回'}工单 #{ticket_id} 的审批（意见：{comment or '未填写'}）",
        risk="high",
    )
    ctx.audit_ok("action.proposed", ticket_id, tool="propose_decide_approval", decision=decision)
    return {"status": "pending_confirmation", "action": action.to_public_dict()}


# --- confirmed execution ------------------------------------------------------
async def _run_graph_background(
    ctx: ToolContext, graph_name: str, inp: dict[str, Any], thread_id: str, ticket_id: int
) -> None:
    graph = ctx.graphs.get(graph_name)
    if graph is None:
        ctx.event_bus.publish(
            AgentEvent(ticket_id, graph_name, "trigger", "error", f"未注册的 Agent：{graph_name}")
        )
        return
    try:
        await graph.ainvoke(inp, config={"configurable": {"thread_id": thread_id}})
    except Exception as exc:  # noqa: BLE001 - surfaced to the UI through the event bus
        ctx.event_bus.publish(
            AgentEvent(ticket_id, graph_name, "error", "error", f"Agent 执行异常: {exc}")
        )


async def execute_ticket_update(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args["ticket_id"])
    acl = await require_ticket_read(ctx, ticket_id)
    if not can_write_ticket(ctx.user, acl):
        raise PermissionDenied(f"无权修改工单 #{ticket_id}。", capability=CAP_TICKET_UPDATE)
    fields = _resolve_field_ids(ctx, dict(args.get("fields") or {}))
    for key in fields:
        ctx.user.require(UPDATABLE_FIELDS[key], f"ticket:{ticket_id}:{key}")
    await ctx.glpi.update_ticket(ticket_id, fields)
    ctx.audit_ok("action.executed", ticket_id, tool="ticket_update", fields=fields)
    return {"ticket_id": ticket_id, "updated_fields": fields}


async def execute_followup(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args["ticket_id"])
    acl = await require_ticket_read(ctx, ticket_id)
    is_private = bool(args.get("is_private"))
    content = sanitize_text(args.get("content"), max_chars=4000)
    if is_private and not can_add_private_note(ctx.user, acl):
        raise PermissionDenied("无权写入私有技术笔记。", capability=CAP_TICKET_PRIVATE_WRITE)
    if not is_private and not can_add_public_followup(ctx.user, acl):
        raise PermissionDenied("无权添加公开跟进。", capability=CAP_FOLLOWUP_PUBLIC_OWN)

    prefix = f"<p><strong>[AI 助手 · 由 {ctx.user.realname or ctx.user.name} 确认提交]</strong></p>"
    await ctx.glpi.add_followup(ticket_id, prefix + content, is_private=is_private)
    ctx.audit_ok("action.executed", ticket_id, tool="followup", is_private=is_private)
    return {"ticket_id": ticket_id, "is_private": is_private, "submitted": True}


async def execute_run_agent(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args["ticket_id"])
    agent = str(args["agent"])
    for capability in AGENT_REQUIREMENTS.get(agent, (CAP_AGENT_TRIGGER,)):
        ctx.user.require(capability, f"ticket:{ticket_id}:{agent}")
    await require_ticket_read(ctx, ticket_id)

    thread_id = f"{agent}-{ticket_id}"
    inp: dict[str, Any] = {"ticket_id": ticket_id, "thread_id": thread_id}
    asyncio.get_running_loop().create_task(
        _run_graph_background(ctx, agent, inp, thread_id, ticket_id)
    )
    ctx.audit_ok("action.executed", ticket_id, tool="run_agent", agent=agent, thread_id=thread_id)
    return {"ticket_id": ticket_id, "agent": agent, "thread_id": thread_id, "started": True}


async def execute_decide_approval(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    ticket_id = int(args["ticket_id"])
    decision = str(args["decision"]).lower()
    comment = sanitize_text(args.get("comment"), max_chars=500)
    ctx.user.require(CAP_APPROVAL_DECIDE, f"ticket:{ticket_id}")
    await require_ticket_read(ctx, ticket_id)

    status_code = 3 if decision == "approve" else 4  # GLPI: 3=ACCEPTED, 4=REFUSED
    updated: list[int] = []
    for validation in await ctx.glpi.get_ticket_validations(ticket_id):
        if int(validation.get("status", 0)) in (1, 2):
            await ctx.glpi.update_validation(int(validation["id"]), status_code, comment)
            updated.append(int(validation["id"]))
    if not updated:
        raise PermissionDenied("没有待处理的审批单。", capability=CAP_APPROVAL_DECIDE)
    ctx.audit_ok(
        "action.executed", ticket_id, tool="decide_approval", decision=decision, validations=updated
    )
    return {"ticket_id": ticket_id, "decision": decision, "validations": updated}


EXECUTORS: dict[str, ToolHandler] = {
    "propose_ticket_update": execute_ticket_update,
    "propose_followup": execute_followup,
    "propose_run_agent": execute_run_agent,
    "propose_decide_approval": execute_decide_approval,
}


# --- registry -----------------------------------------------------------------
def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="whoami",
        description="查看当前登录用户在 AI 助手内的身份、角色与已授予能力（用于解释权限边界）。",
        parameters=_obj({}),
        handler=tool_whoami,
    ),
    ToolSpec(
        name="list_tickets",
        description="列出当前用户有权查看的工单（员工仅本人提单，工程师为本组/指派工单，主管与管理员为全部）。",
        parameters=_obj(
            {
                "status": {"type": "integer", "description": "可选，GLPI 状态码 1-6"},
                "limit": {"type": "integer", "description": "返回条数，默认 10，最大 20"},
            }
        ),
        handler=tool_list_tickets,
    ),
    ToolSpec(
        name="get_ticket",
        description="读取工单详情（标题、正文、状态、优先级、分类、关联 CMDB 资产、SLA）。仅限有权访问的工单。",
        parameters=_obj({"ticket_id": {"type": "integer", "description": "工单 ID"}}),
        handler=tool_get_ticket,
    ),
    ToolSpec(
        name="get_ticket_timeline",
        description="读取工单跟进、解决方案与审批记录。私有技术笔记仅对有权限的工程师/主管可见。",
        parameters=_obj({"ticket_id": {"type": "integer", "description": "工单 ID"}}),
        handler=tool_get_ticket_timeline,
    ),
    ToolSpec(
        name="search_knowledge_base",
        description="检索企业 SOP 知识库，返回最相关的文章标题与摘要。",
        parameters=_obj(
            {
                "query": {"type": "string", "description": "检索关键词或问题描述"},
                "top_k": {"type": "integer", "description": "返回条数，默认 3"},
            },
            ["query"],
        ),
        handler=tool_search_knowledge_base,
    ),
    ToolSpec(
        name="search_cmdb_assets",
        description="检索 CMDB 资产（服务器/网络设备）。员工仅可检索与自己工单关联的资产。",
        parameters=_obj(
            {
                "query": {"type": "string", "description": "资产名称、序列号或特征"},
                "top_k": {"type": "integer", "description": "返回条数，默认 3"},
            },
            ["query"],
        ),
        handler=tool_search_cmdb_assets,
    ),
    ToolSpec(
        name="find_similar_tickets",
        description="查找与描述相似的历史已解决工单（结果已按当前用户可见范围过滤）。",
        parameters=_obj(
            {
                "query": {"type": "string", "description": "问题描述"},
                "top_k": {"type": "integer", "description": "返回条数，默认 3"},
            },
            ["query"],
        ),
        handler=tool_find_similar_tickets,
    ),
    ToolSpec(
        name="get_sla_status",
        description="查询工单 SLA 截止时间、剩余时长与状态（正常/风险/已超时）。",
        parameters=_obj({"ticket_id": {"type": "integer", "description": "工单 ID"}}),
        handler=tool_get_sla_status,
    ),
    ToolSpec(
        name="explain_compliance_policy",
        description="对一段申请内容做合规预判，返回命中条款、结论与相关 SOP（用于解释为何被驳回/需要补充材料）。",
        parameters=_obj(
            {
                "title": {"type": "string", "description": "申请标题"},
                "content": {"type": "string", "description": "申请正文"},
            },
            ["title"],
        ),
        handler=tool_explain_compliance_policy,
    ),
    ToolSpec(
        name="get_ops_report",
        description="获取运营指标汇总（工单状态/优先级分布、SLA 风险、知识库与 CMDB 规模）。仅主管与管理员。",
        parameters=_obj({}),
        handler=tool_get_ops_report,
    ),
    ToolSpec(
        name="list_audit_records",
        description="查看 AI 助手的审计记录（谁在何时调用了什么工具、是否被拒绝）。仅主管与管理员。",
        parameters=_obj(
            {
                "limit": {"type": "integer", "description": "返回条数，默认 20"},
                "ticket_id": {"type": "integer", "description": "可选，按工单过滤"},
            }
        ),
        handler=tool_list_audit_records,
    ),
    ToolSpec(
        name="propose_ticket_update",
        description="提出修改工单字段的待确认动作（不会立即执行，需用户在界面确认）。可改字段受权限限制。",
        parameters=_obj(
            {
                "ticket_id": {"type": "integer"},
                "fields": {
                    "type": "object",
                    "description": "允许的键：priority、urgency、impact、itilcategories_id、_groups_id_assign、status、name、content",
                    "additionalProperties": True,
                },
                "reason": {"type": "string", "description": "修改原因"},
            },
            ["ticket_id", "fields"],
        ),
        handler=tool_propose_ticket_update,
        risk="write",
    ),
    ToolSpec(
        name="propose_followup",
        description="提出向工单添加跟进/私有笔记的待确认动作（需用户确认后才写入 GLPI）。",
        parameters=_obj(
            {
                "ticket_id": {"type": "integer"},
                "content": {"type": "string"},
                "is_private": {"type": "boolean", "description": "是否写入私有技术笔记"},
            },
            ["ticket_id", "content"],
        ),
        handler=tool_propose_followup,
        risk="write",
    ),
    ToolSpec(
        name="propose_run_agent",
        description="提出触发子 Agent 的待确认动作：triage(语义分诊)、diagnosis(排障诊断)、compliance(合规预审)、distill(知识沉淀)、supervisor(统一编排)。",
        parameters=_obj(
            {
                "ticket_id": {"type": "integer"},
                "agent": {
                    "type": "string",
                    "enum": ["triage", "diagnosis", "compliance", "distill", "supervisor"],
                },
            },
            ["ticket_id", "agent"],
        ),
        handler=tool_propose_run_agent,
        risk="write",
    ),
    ToolSpec(
        name="propose_decide_approval",
        description="提出批准/驳回工单审批的待确认动作。仅审批人（主管/管理员）可用。",
        parameters=_obj(
            {
                "ticket_id": {"type": "integer"},
                "decision": {"type": "string", "enum": ["approve", "reject"]},
                "comment": {"type": "string", "description": "审批意见"},
            },
            ["ticket_id", "decision"],
        ),
        handler=tool_propose_decide_approval,
        risk="write",
    ),
)

TOOL_REGISTRY: dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_SPECS}


def openai_tools() -> list[dict[str, Any]]:
    return [spec.to_openai_tool() for spec in TOOL_SPECS]


async def execute_tool(ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute a tool with authorization + audit. Denials are returned, not raised."""
    spec = TOOL_REGISTRY.get(name)
    if spec is None:
        ctx.audit_denied("tool.call", f"未知工具 {name}", tool=name)
        return {"error": f"未知工具：{name}", "denied": True}
    try:
        result = await spec.handler(ctx, args or {})
    except PermissionDenied as exc:
        ctx.audit.record(
            actor_id=ctx.user.user_id,
            actor_name=ctx.user.name,
            actor_role=ctx.user.role,
            action=f"tool.{name}",
            outcome=OUTCOME_DENIED,
            ticket_id=ctx.current_ticket_id,
            detail={"reason": str(exc), "capability": exc.capability, "args": _safe_args(args)},
        )
        return {"error": str(exc), "denied": True, "capability": exc.capability}
    except Exception as exc:  # noqa: BLE001 - tool failures must not crash the agent loop
        ctx.audit.record(
            actor_id=ctx.user.user_id,
            actor_name=ctx.user.name,
            actor_role=ctx.user.role,
            action=f"tool.{name}",
            outcome=OUTCOME_ERROR,
            ticket_id=ctx.current_ticket_id,
            detail={"error": str(exc), "args": _safe_args(args)},
        )
        return {"error": f"工具执行失败：{exc}", "failed": True}
    return redact_secrets_in_result(result)


def _safe_args(args: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(args, dict):
        return {}
    return {k: (str(v)[:200]) for k, v in args.items()}


def redact_secrets_in_result(result: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {"value": redact_secrets(str(result))}
    cleaned: dict[str, Any] = {}
    for key, value in result.items():
        if isinstance(value, str):
            cleaned[key] = redact_secrets(value)
        elif isinstance(value, list):
            cleaned[key] = [
                redact_secrets_in_result(item) if isinstance(item, dict) else redact_secrets(str(item))
                if isinstance(item, str)
                else item
                for item in value
            ]
        elif isinstance(value, dict):
            cleaned[key] = redact_secrets_in_result(value)
        else:
            cleaned[key] = value
    return cleaned
