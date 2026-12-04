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

from app.config import settings
from app.event_bus import AgentEvent, event_bus
from app.glpi_client import GLPIClient
from app.graphs.compliance_graph import build_compliance_graph
from app.graphs.diagnosis_graph import build_diagnosis_graph
from app.graphs.distill_graph import build_distill_graph
from app.graphs.preflight_graph import build_preflight_graph
from app.graphs.triage_graph import build_triage_graph
from app.knowledge import knowledge_index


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


class AppRuntime:
    def __init__(self) -> None:
        self.glpi = GLPIClient()
        self.checkpointer: AsyncSqliteSaver | None = None
        self.triage_graph: Any = None
        self.diagnosis_graph: Any = None
        self.compliance_graph: Any = None
        self.preflight_graph: Any = None
        self.distill_graph: Any = None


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
        yield


app = FastAPI(title="Legacy ITSM AI Agent Sidecar", version="0.1.0", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "service": "ai-sidecar"}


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
        if event == "new":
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
async def preflight_check(req: PreFlightRequest) -> dict[str, Any]:
    result = await runtime.preflight_graph.ainvoke(
        {"title": req.title, "content": req.content}
    )
    return {
        "should_deflect": bool(result.get("should_deflect", False)),
        "summary": result.get("summary", ""),
        "self_heal_steps": result.get("self_heal_steps", []),
        "kb_hits": result.get("kb_hits", []),
    }


@app.post("/agents/triage/{ticket_id}")
async def trigger_triage(ticket_id: int, background_tasks: BackgroundTasks) -> dict[str, Any]:
    thread_id = f"triage-{ticket_id}"
    background_tasks.add_task(
        _run_graph_safe,
        runtime.triage_graph,
        {"ticket_id": ticket_id, "thread_id": thread_id},
        thread_id,
        ticket_id,
        "triage",
    )
    return {"started": True, "thread_id": thread_id}


@app.post("/agents/diagnose/{ticket_id}")
async def trigger_diagnosis(ticket_id: int, background_tasks: BackgroundTasks) -> dict[str, Any]:
    thread_id = f"diagnosis-{ticket_id}"
    background_tasks.add_task(
        _run_graph_safe,
        runtime.diagnosis_graph,
        {"ticket_id": ticket_id},
        thread_id,
        ticket_id,
        "diagnosis",
    )
    return {"started": True, "thread_id": thread_id}


@app.post("/agents/compliance/{ticket_id}")
async def trigger_compliance(ticket_id: int, background_tasks: BackgroundTasks) -> dict[str, Any]:
    thread_id = f"compliance-{ticket_id}"
    background_tasks.add_task(
        _run_graph_safe,
        runtime.compliance_graph,
        {"ticket_id": ticket_id, "thread_id": thread_id},
        thread_id,
        ticket_id,
        "compliance",
    )
    return {"started": True, "thread_id": thread_id}


@app.post("/agents/distill/{ticket_id}")
async def trigger_distill(ticket_id: int, background_tasks: BackgroundTasks) -> dict[str, Any]:
    thread_id = f"distill-{ticket_id}"
    background_tasks.add_task(
        _run_graph_safe,
        runtime.distill_graph,
        {"ticket_id": ticket_id, "thread_id": thread_id},
        thread_id,
        ticket_id,
        "distill",
    )
    return {"started": True, "thread_id": thread_id}


@app.post("/agents/resume/{thread_id}")
async def resume_hitl(thread_id: str, req: ResumeRequest) -> dict[str, Any]:
    graph_map = {
        "triage": runtime.triage_graph,
        "compliance": runtime.compliance_graph,
        "distill": runtime.distill_graph,
    }
    graph = graph_map.get(req.graph)
    if not graph:
        raise HTTPException(status_code=400, detail=f"Unsupported graph: {req.graph}")

    await graph.ainvoke(
        Command(resume=req.payload),
        config={"configurable": {"thread_id": thread_id}},
    )
    return {"resumed": True, "thread_id": thread_id}


@app.get("/agents/state/{ticket_id}")
async def get_ticket_agent_state(ticket_id: int) -> dict[str, Any]:
    return event_bus.get_ticket_state(ticket_id)


@app.get("/agents/stream/{ticket_id}")
async def stream_ticket_events(ticket_id: int, request: Request):
    queue = event_bus.subscribe(ticket_id)

    async def event_generator():
        try:
            # Send existing history snapshot first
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


@app.post("/internal/reset")
async def reset_sidecar_state() -> dict[str, Any]:
    event_bus.reset()
    knowledge_index.reset()
    if runtime.checkpointer and hasattr(runtime.checkpointer, "conn"):
        try:
            await runtime.checkpointer.conn.execute("DELETE FROM checkpoints")
            await runtime.checkpointer.conn.execute("DELETE FROM writes")
            await runtime.checkpointer.conn.commit()
        except Exception:
            pass
    return {"reset": True}
