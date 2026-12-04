from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from app.actions import action_store
from app.audit import audit_log
from app.config import settings
from app.event_bus import AgentEvent, event_bus
from app.glpi_client import GLPIClient
from app.graphs.compliance_graph import build_compliance_graph
from app.graphs.copilot_graph import ChatSessionStore, build_copilot_graph
from app.graphs.diagnosis_graph import build_diagnosis_graph
from app.graphs.distill_graph import build_distill_graph
from app.graphs.ops_graph import (
    build_closure_quality_graph,
    build_duplicate_graph,
    build_ops_report_graph,
    build_sla_graph,
)
from app.graphs.preflight_graph import build_preflight_graph
from app.graphs.supervisor_graph import build_supervisor_graph
from app.graphs.triage_graph import build_triage_graph
from app.guardrails import RateLimiter, RateLimitExceeded
from app.identity import (
    CAP_AGENT_TRIGGER,
    CAP_APPROVAL_DECIDE,
    CAP_AUDIT_READ,
    CAP_KB_WRITE,
    CAP_OPS_REPORT,
    CAP_TICKET_ASSIGN,
    CAP_TICKET_PRIVATE_WRITE,
    IdentityError,
    PermissionDenied,
    UserContext,
    verify_identity,
)
from app.knowledge import knowledge_index
from app.llm import has_live_llm
from app.tools import EXECUTORS, ToolContext, require_ticket_read


def verify_glpi_signature(body: bytes, timestamp: str | None, signature: str | None) -> bool:
    if not settings.webhook_secret:
        return True
    if not signature or not timestamp:
        return False
    expected = hmac.new(
        settings.webhook_secret.encode("utf-8"),
        body + timestamp.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


class PreFlightRequest(BaseModel):
    title: str
    content: str = ""


class ResumeRequest(BaseModel):
    graph: str  # triage | compliance | distill
    payload: dict[str, Any]


class ChatRequest(BaseModel):
    message: str
    ticket_id: int | None = None


class OpsRequest(BaseModel):
    escalate: bool = False


class AppRuntime:
    def __init__(self) -> None:
        self.glpi = GLPIClient()
        self.checkpointer: AsyncSqliteSaver | None = None
        self.triage_graph: Any = None
        self.diagnosis_graph: Any = None
        self.compliance_graph: Any = None
        self.preflight_graph: Any = None
        self.distill_graph: Any = None
        self.supervisor_graph: Any = None
        self.copilot_graph: Any = None
        self.ops_graphs: dict[str, Any] = {}
        self.graphs: dict[str, Any] = {}
        self.sessions = ChatSessionStore()
        self.rate_limiter = RateLimiter()


runtime = AppRuntime()


@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs(os.path.dirname(settings.checkpoint_db_path) or ".", exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(settings.checkpoint_db_path) as cp:
        runtime.checkpointer = cp
        runtime.triage_graph = build_triage_graph(runtime.glpi, knowledge_index, cp)
        runtime.diagnosis_graph = build_diagnosis_graph(runtime.glpi, knowledge_index, cp)
        runtime.compliance_graph = build_compliance_graph(runtime.glpi, knowledge_index, cp)
        runtime.preflight_graph = build_preflight_graph(runtime.glpi, knowledge_index)
        runtime.distill_graph = build_distill_graph(runtime.glpi, knowledge_index, cp)

        runtime.graphs = {
            "triage": runtime.triage_graph,
            "diagnosis": runtime.diagnosis_graph,
            "compliance": runtime.compliance_graph,
            "distill": runtime.distill_graph,
        }
        runtime.supervisor_graph = build_supervisor_graph(
            runtime.glpi, knowledge_index, runtime.graphs
        )
        runtime.graphs["supervisor"] = runtime.supervisor_graph

        runtime.ops_graphs = {
            "sla": build_sla_graph(runtime.glpi, knowledge_index),
            "duplicates": build_duplicate_graph(runtime.glpi, knowledge_index),
            "closure": build_closure_quality_graph(runtime.glpi, knowledge_index),
            "report": build_ops_report_graph(runtime.glpi, knowledge_index),
        }

        runtime.copilot_graph = build_copilot_graph(
            glpi=runtime.glpi,
            kb=knowledge_index,
            audit=audit_log,
            actions=action_store,
            event_bus=event_bus,
            graphs=runtime.graphs,
            sessions=runtime.sessions,
        )
        yield


app = FastAPI(title="Legacy ITSM AI Agent Sidecar", version="0.2.0", lifespan=lifespan)


# --- identity ----------------------------------------------------------------
async def current_user(request: Request) -> UserContext:
    """Authenticate the caller from the plugin-signed identity headers."""
    body = await request.body()
    try:
        return verify_identity(
            identity_b64=request.headers.get("x-ai-identity"),
            timestamp=request.headers.get("x-ai-timestamp"),
            signature=request.headers.get("x-ai-signature"),
            method=request.method,
            path=request.url.path,
            body=body,
        )
    except IdentityError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def tool_context(user: UserContext, ticket_id: int | None = None) -> ToolContext:
    return ToolContext(
        user=user,
        glpi=runtime.glpi,
        kb=knowledge_index,
        audit=audit_log,
        actions=action_store,
        event_bus=event_bus,
        graphs=runtime.graphs,
        current_ticket_id=ticket_id,
    )


def require_capability(user: UserContext, capability: str, ticket_id: int | None = None) -> None:
    if not user.has(capability):
        audit_log.record(
            actor_id=user.user_id,
            actor_name=user.name,
            actor_role=user.role,
            action="endpoint.denied",
            outcome="denied",
            ticket_id=ticket_id,
            detail={"capability": capability},
        )
        raise HTTPException(status_code=403, detail=f"缺少权限：{capability}")


async def require_ticket_access(user: UserContext, ticket_id: int) -> None:
    ctx = tool_context(user, ticket_id)
    try:
        await require_ticket_read(ctx, ticket_id)
    except PermissionDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "ai-sidecar",
        "llm_configured": has_live_llm(),
        "supervisor_enabled": settings.supervisor_enabled,
    }


async def _run_graph_safe(graph: Any, inp: dict[str, Any], thread_id: str, ticket_id: int, name: str) -> None:
    try:
        await graph.ainvoke(inp, config={"configurable": {"thread_id": thread_id}})
    except Exception as exc:
        event_bus.publish(
            AgentEvent(ticket_id, name, "error", "error", f"Agent 执行异常: {exc}")
        )


@app.post("/hooks/glpi")
async def receive_glpi_hook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_glpi_signature: str | None = Header(default=None),
    x_glpi_timestamp: str | None = Header(default=None),
) -> dict[str, Any]:
    raw_body = await request.body()
    if not verify_glpi_signature(raw_body, x_glpi_timestamp, x_glpi_signature):
        raise HTTPException(status_code=401, detail="Invalid GLPI webhook signature")

    payload = json.loads(raw_body.decode("utf-8"))
    event = str(payload.get("event", ""))
    itemtype = str(payload.get("itemtype", "Ticket"))
    ticket_id = int(payload.get("items_id") or payload.get("id") or 0)
    status = payload.get("status")

    if itemtype == "Ticket" and ticket_id > 0:
        use_supervisor = settings.supervisor_enabled and has_live_llm()
        if event == "new":
            if use_supervisor:
                tid = f"supervisor-{ticket_id}"
                background_tasks.add_task(
                    _run_graph_safe,
                    runtime.supervisor_graph,
                    {"ticket_id": ticket_id, "thread_id": tid},
                    tid,
                    ticket_id,
                    "supervisor",
                )
            else:
                triage_tid = f"triage-{ticket_id}"
                background_tasks.add_task(
                    _run_graph_safe,
                    runtime.triage_graph,
                    {"ticket_id": ticket_id, "thread_id": triage_tid},
                    triage_tid,
                    ticket_id,
                    "triage",
                )
                # Also auto-trigger compliance check for DEMAND_TYPE (type == 2)
                if int(payload.get("type", 1)) == 2:
                    comp_tid = f"compliance-{ticket_id}"
                    background_tasks.add_task(
                        _run_graph_safe,
                        runtime.compliance_graph,
                        {"ticket_id": ticket_id, "thread_id": comp_tid},
                        comp_tid,
                        ticket_id,
                        "compliance",
                    )
        elif event == "update" and int(status or 0) in (5, 6):
            if use_supervisor:
                tid = f"supervisor-{ticket_id}"
                background_tasks.add_task(
                    _run_graph_safe,
                    runtime.supervisor_graph,
                    {"ticket_id": ticket_id, "thread_id": tid},
                    tid,
                    ticket_id,
                    "supervisor",
                )
            else:
                distill_tid = f"distill-{ticket_id}"
                background_tasks.add_task(
                    _run_graph_safe,
                    runtime.distill_graph,
                    {"ticket_id": ticket_id, "thread_id": distill_tid},
                    distill_tid,
                    ticket_id,
                    "distill",
                )

    return {"accepted": True, "event": event, "ticket_id": ticket_id}


@app.post("/agents/preflight")
async def preflight_check(req: PreFlightRequest, request: Request) -> dict[str, Any]:
    await current_user(request)
    result = await runtime.preflight_graph.ainvoke(
        {"title": req.title, "content": req.content}
    )
    return {
        "should_deflect": bool(result.get("should_deflect", False)),
        "summary": result.get("summary", ""),
        "self_heal_steps": result.get("self_heal_steps", []),
        "kb_hits": result.get("kb_hits", []),
    }


async def _trigger_agent(
    agent: str, ticket_id: int, background_tasks: BackgroundTasks, user: UserContext
) -> dict[str, Any]:
    capability = {
        "triage": CAP_TICKET_ASSIGN,
        "diagnosis": CAP_AGENT_TRIGGER,
        "compliance": CAP_AGENT_TRIGGER,
        "distill": CAP_KB_WRITE,
        "supervisor": CAP_TICKET_ASSIGN,
    }[agent]
    require_capability(user, capability, ticket_id)
    if agent == "diagnosis":
        require_capability(user, CAP_TICKET_PRIVATE_WRITE, ticket_id)
    await require_ticket_access(user, ticket_id)

    graph = runtime.graphs[agent]
    thread_id = f"{agent}-{ticket_id}"
    background_tasks.add_task(
        _run_graph_safe,
        graph,
        {"ticket_id": ticket_id, "thread_id": thread_id},
        thread_id,
        ticket_id,
        agent,
    )
    audit_log.record(
        actor_id=user.user_id,
        actor_name=user.name,
        actor_role=user.role,
        action=f"agent.trigger.{agent}",
        outcome="allowed",
        ticket_id=ticket_id,
        detail={"thread_id": thread_id},
    )
    return {"started": True, "thread_id": thread_id, "agent": agent}


@app.post("/agents/triage/{ticket_id}")
async def trigger_triage(ticket_id: int, request: Request, background_tasks: BackgroundTasks) -> dict[str, Any]:
    user = await current_user(request)
    return await _trigger_agent("triage", ticket_id, background_tasks, user)


@app.post("/agents/diagnose/{ticket_id}")
async def trigger_diagnosis(ticket_id: int, request: Request, background_tasks: BackgroundTasks) -> dict[str, Any]:
    user = await current_user(request)
    return await _trigger_agent("diagnosis", ticket_id, background_tasks, user)


@app.post("/agents/compliance/{ticket_id}")
async def trigger_compliance(ticket_id: int, request: Request, background_tasks: BackgroundTasks) -> dict[str, Any]:
    user = await current_user(request)
    return await _trigger_agent("compliance", ticket_id, background_tasks, user)


@app.post("/agents/distill/{ticket_id}")
async def trigger_distill(ticket_id: int, request: Request, background_tasks: BackgroundTasks) -> dict[str, Any]:
    user = await current_user(request)
    return await _trigger_agent("distill", ticket_id, background_tasks, user)


@app.post("/agents/supervise/{ticket_id}")
async def trigger_supervisor(ticket_id: int, request: Request, background_tasks: BackgroundTasks) -> dict[str, Any]:
    user = await current_user(request)
    require_capability(user, CAP_AGENT_TRIGGER, ticket_id)
    return await _trigger_agent("supervisor", ticket_id, background_tasks, user)


@app.post("/agents/resume/{thread_id}")
async def resume_hitl(thread_id: str, req: ResumeRequest, request: Request) -> dict[str, Any]:
    user = await current_user(request)
    graph_map = {
        "triage": runtime.triage_graph,
        "compliance": runtime.compliance_graph,
        "distill": runtime.distill_graph,
    }
    graph = graph_map.get(req.graph)
    if not graph:
        raise HTTPException(status_code=400, detail=f"Unsupported graph: {req.graph}")

    capability = {
        "triage": CAP_TICKET_ASSIGN,
        "compliance": CAP_APPROVAL_DECIDE,
        "distill": CAP_KB_WRITE,
    }[req.graph]
    require_capability(user, capability)

    pending = event_bus.get_pending_hitl(thread_id)
    if pending is None:
        raise HTTPException(status_code=404, detail="没有等待确认的任务（可能已处理或已过期）")
    hitl = pending
    ticket_id = int(hitl.get("ticket_id") or 0)
    if ticket_id > 0:
        await require_ticket_access(user, ticket_id)

    await graph.ainvoke(
        Command(resume=req.payload),
        config={"configurable": {"thread_id": thread_id}},
    )
    audit_log.record(
        actor_id=user.user_id,
        actor_name=user.name,
        actor_role=user.role,
        action=f"hitl.resume.{req.graph}",
        outcome="allowed",
        ticket_id=ticket_id or None,
        detail={"thread_id": thread_id, "payload": req.payload},
    )
    return {"resumed": True, "thread_id": thread_id}


@app.get("/agents/state/{ticket_id}")
async def get_ticket_agent_state(ticket_id: int, request: Request) -> dict[str, Any]:
    user = await current_user(request)
    await require_ticket_access(user, ticket_id)
    return event_bus.get_ticket_state(ticket_id)


@app.get("/agents/stream/{ticket_id}")
async def stream_ticket_events(ticket_id: int, request: Request):
    user = await current_user(request)
    await require_ticket_access(user, ticket_id)
    queue = event_bus.subscribe(ticket_id)

    async def event_generator():
        try:
            snap = event_bus.get_ticket_state(ticket_id)
            yield {"event": "snapshot", "data": json.dumps(snap, ensure_ascii=False)}
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield {"event": "agent_event", "data": json.dumps(ev, ensure_ascii=False)}
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "{}"}
        finally:
            event_bus.unsubscribe(ticket_id, queue)

    return EventSourceResponse(event_generator())


# --- copilot -----------------------------------------------------------------
@app.post("/chat")
async def chat(req: ChatRequest, request: Request) -> dict[str, Any]:
    user = await current_user(request)
    try:
        runtime.rate_limiter.check(user.user_id)
    except RateLimitExceeded as exc:
        audit_log.record(
            actor_id=user.user_id,
            actor_name=user.name,
            actor_role=user.role,
            action="chat.rate_limited",
            outcome="denied",
            ticket_id=req.ticket_id,
            detail={},
        )
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    history = runtime.sessions.get(ChatSessionStore.key(user.user_id, req.ticket_id))
    state = await runtime.copilot_graph.ainvoke(
        {
            "user": user.to_dict(),
            "ticket_id": req.ticket_id,
            "question": req.message,
            "history": history,
        }
    )
    return {
        "answer": state.get("answer", ""),
        "tool_calls": state.get("tool_calls", []),
        "pending_actions": state.get("pending_actions", []),
        "blocked": state.get("blocked"),
        "error": state.get("error"),
        "identity": {
            "user_id": user.user_id,
            "name": user.name,
            "role": user.role,
            "profile": user.profile,
            "capabilities": sorted(user.capabilities),
        },
    }


@app.post("/chat/actions/{action_id}/confirm")
async def confirm_chat_action(action_id: str, request: Request) -> dict[str, Any]:
    user = await current_user(request)
    action = action_store.get(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="待确认动作不存在或已过期")
    if action.actor_id != user.user_id:
        audit_log.record(
            actor_id=user.user_id,
            actor_name=user.name,
            actor_role=user.role,
            action="action.confirm",
            outcome="denied",
            ticket_id=action.ticket_id,
            detail={"reason": "非本人提出的动作", "action_id": action_id},
        )
        raise HTTPException(status_code=403, detail="只能确认本人提出的动作")

    executor = EXECUTORS.get(action.tool)
    if executor is None:
        raise HTTPException(status_code=400, detail=f"不支持的动作类型：{action.tool}")

    action_store.pop(action_id)
    ctx = tool_context(user, action.ticket_id)
    try:
        result = await executor(ctx, action.args)
    except PermissionDenied as exc:
        audit_log.record(
            actor_id=user.user_id,
            actor_name=user.name,
            actor_role=user.role,
            action="action.confirm",
            outcome="denied",
            ticket_id=action.ticket_id,
            detail={"tool": action.tool, "reason": str(exc)},
        )
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        audit_log.record(
            actor_id=user.user_id,
            actor_name=user.name,
            actor_role=user.role,
            action="action.confirm",
            outcome="error",
            ticket_id=action.ticket_id,
            detail={"tool": action.tool, "error": str(exc)},
        )
        raise HTTPException(status_code=500, detail=f"执行失败：{exc}") from exc

    audit_log.record(
        actor_id=user.user_id,
        actor_name=user.name,
        actor_role=user.role,
        action="action.confirmed",
        outcome="allowed",
        ticket_id=action.ticket_id,
        detail={"tool": action.tool, "args": action.args, "result": result},
    )
    return {"confirmed": True, "tool": action.tool, "result": result}


@app.post("/chat/actions/{action_id}/reject")
async def reject_chat_action(action_id: str, request: Request) -> dict[str, Any]:
    user = await current_user(request)
    action = action_store.pop(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="待确认动作不存在或已过期")
    if action.actor_id != user.user_id:
        raise HTTPException(status_code=403, detail="只能取消本人提出的动作")
    audit_log.record(
        actor_id=user.user_id,
        actor_name=user.name,
        actor_role=user.role,
        action="action.rejected",
        outcome="allowed",
        ticket_id=action.ticket_id,
        detail={"tool": action.tool, "args": action.args},
    )
    return {"rejected": True, "action_id": action_id}


@app.get("/chat/history")
async def chat_history(request: Request, ticket_id: int | None = None) -> dict[str, Any]:
    user = await current_user(request)
    return {
        "history": runtime.sessions.get(ChatSessionStore.key(user.user_id, ticket_id)),
    }


@app.get("/chat/whoami")
async def chat_whoami(request: Request) -> dict[str, Any]:
    user = await current_user(request)
    return user.to_dict()


@app.get("/audit")
async def list_audit(
    request: Request, limit: int = 50, ticket_id: int | None = None
) -> dict[str, Any]:
    user = await current_user(request)
    require_capability(user, CAP_AUDIT_READ)
    return {"records": audit_log.query(ticket_id=ticket_id, limit=limit)}


# --- ops agents --------------------------------------------------------------
@app.post("/agents/ops/{kind}")
async def run_ops_agent(kind: str, req: OpsRequest, request: Request) -> dict[str, Any]:
    user = await current_user(request)
    graph = runtime.ops_graphs.get(kind)
    if graph is None:
        raise HTTPException(status_code=400, detail=f"未知的运营 Agent：{kind}")

    require_capability(user, CAP_OPS_REPORT if kind == "report" else CAP_AGENT_TRIGGER)
    if req.escalate:
        require_capability(user, CAP_TICKET_PRIVATE_WRITE)

    result = await graph.ainvoke({"kind": kind, "escalate": req.escalate})
    audit_log.record(
        actor_id=user.user_id,
        actor_name=user.name,
        actor_role=user.role,
        action=f"ops.{kind}",
        outcome="allowed",
        detail={"escalate": req.escalate, "findings": len(result.get("findings") or [])},
    )
    return {
        "kind": kind,
        "summary": result.get("summary", ""),
        "findings": result.get("findings", []),
        "metrics": result.get("metrics", {}),
    }


@app.post("/internal/reset")
async def reset_sidecar_state(
    request: Request, x_internal_token: str | None = Header(default=None)
) -> dict[str, Any]:
    authorized = bool(settings.internal_reset_token) and hmac.compare_digest(
        str(x_internal_token or ""), settings.internal_reset_token
    )
    if not authorized:
        user = await current_user(request)
        if user.role != "admin":
            raise HTTPException(status_code=403, detail="仅内部令牌或超级管理员可重置")
    event_bus.reset()
    knowledge_index.reset()
    action_store.reset()
    runtime.sessions.reset()
    runtime.rate_limiter.reset()
    if runtime.checkpointer and hasattr(runtime.checkpointer, "conn"):
        try:
            await runtime.checkpointer.conn.execute("DELETE FROM checkpoints")
            await runtime.checkpointer.conn.execute("DELETE FROM writes")
            await runtime.checkpointer.conn.commit()
        except Exception:
            pass
    return {"reset": True}
