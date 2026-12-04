"""Supervisor agent: decides which sub-agents to run for a ticket and orchestrates them.

The LLM proposes a plan, but the plan is always intersected with a deterministic rule
guard (ticket status / type / pending approval), so the model can never schedule an
agent that would be invalid or unsafe for the ticket.
"""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.event_bus import AgentEvent, event_bus
from app.glpi_client import GLPIClient, strip_html
from app.knowledge import KnowledgeIndex
from app.llm import has_live_llm, invoke_json_llm
from app.sla import OPEN_STATUSES

AGENT_ORDER = ("triage", "compliance", "diagnosis", "distill")


class SupervisorState(TypedDict, total=False):
    ticket_id: int
    thread_id: str
    title: str
    content: str
    status: int
    type: int
    priority: int
    has_pending_validation: bool
    allowed: list[str]
    plan: list[str]
    plan_reason: str
    results: dict[str, Any]
    summary: str


def allowed_agents(
    *, status: int, ticket_type: int, has_pending_validation: bool
) -> list[str]:
    allowed: list[str] = []
    if status in (1, 2):
        allowed.append("triage")
    if status in OPEN_STATUSES and (ticket_type == 2 or has_pending_validation):
        allowed.append("compliance")
    if status in OPEN_STATUSES and ticket_type == 1:
        allowed.append("diagnosis")
    if status in (5, 6):
        allowed.append("distill")
    return [a for a in AGENT_ORDER if a in allowed]


def rule_plan(allowed: list[str]) -> list[str]:
    return list(allowed)


def build_supervisor_graph(glpi: GLPIClient, kb: KnowledgeIndex, graphs: dict[str, Any]):
    async def load_ticket(state: SupervisorState) -> dict[str, Any]:
        tid = int(state["ticket_id"])
        event_bus.publish(
            AgentEvent(tid, "supervisor", "load_ticket", "running", f"Supervisor 正在分析工单 #{tid} 并制定 Agent 编排计划...")
        )
        await kb.sync(glpi)
        ticket = await glpi.get_ticket(tid)
        validations = await glpi.get_ticket_validations(tid)
        has_pending = any(int(v.get("status", 0)) in (1, 2) for v in validations)
        status = int(ticket.get("status") or 1)
        ticket_type = int(ticket.get("type") or 1)
        return {
            "title": str(ticket.get("name", "")),
            "content": strip_html(str(ticket.get("content", ""))),
            "status": status,
            "type": ticket_type,
            "priority": int(ticket.get("priority") or 3),
            "has_pending_validation": has_pending,
            "allowed": allowed_agents(
                status=status, ticket_type=ticket_type, has_pending_validation=has_pending
            ),
        }

    async def plan(state: SupervisorState) -> dict[str, Any]:
        tid = int(state["ticket_id"])
        allowed = list(state.get("allowed") or [])
        if not allowed:
            event_bus.publish(
                AgentEvent(tid, "supervisor", "plan", "completed", "该工单当前状态无需编排任何 Agent。")
            )
            return {"plan": [], "plan_reason": "规则护栏判定无需编排"}

        sys_prompt = (
            "你是 ITSM Agent 编排器。根据工单信息，从候选 Agent 中选择需要执行的子集并排序，输出严格 JSON："
            '{"plan": ["triage"], "reason": "中文理由"}。'
            "候选含义：triage=语义分诊改派；compliance=安全合规预审；diagnosis=排障诊断检查单；distill=结单知识沉淀。"
            "只能从候选列表中选择，不得新增。"
        )
        user_prompt = (
            f"标题: {state.get('title')}\n正文: {state.get('content')}\n"
            f"状态: {state.get('status')} 类型: {state.get('type')} 优先级: {state.get('priority')}\n"
            f"候选 Agent: {allowed}"
        )
        llm_res = await invoke_json_llm(sys_prompt, user_prompt)

        if llm_res and isinstance(llm_res.get("plan"), list):
            proposed = [str(a) for a in llm_res["plan"]]
            plan_list = [a for a in AGENT_ORDER if a in proposed and a in allowed]
            reason = str(llm_res.get("reason", ""))
            source = "LLM 规划"
        else:
            plan_list = rule_plan(allowed)
            reason = "未配置或调用 LLM 失败，降级为规则编排"
            source = "规则编排"
            if not has_live_llm():
                event_bus.publish(
                    AgentEvent(
                        tid,
                        "supervisor",
                        "plan",
                        "running",
                        "⚠️ 未配置 LLM_API_KEY，Supervisor 降级为规则编排。",
                    )
                )

        event_bus.publish(
            AgentEvent(
                tid,
                "supervisor",
                "plan",
                "running",
                f"{source}：计划执行 {plan_list or '无'}（候选：{allowed}）",
                {"plan": plan_list, "allowed": allowed, "reason": reason},
            )
        )
        return {"plan": plan_list, "plan_reason": reason}

    async def run_agents(state: SupervisorState) -> dict[str, Any]:
        tid = int(state["ticket_id"])
        results: dict[str, Any] = {}
        for agent in state.get("plan") or []:
            graph = graphs.get(agent)
            if graph is None:
                results[agent] = {"status": "skipped", "reason": "未注册"}
                continue
            thread_id = f"{agent}-{tid}"
            event_bus.publish(
                AgentEvent(tid, "supervisor", "run_agents", "running", f"正在调度 {agent} Agent...")
            )
            try:
                res = await graph.ainvoke(
                    {"ticket_id": tid, "thread_id": thread_id},
                    config={"configurable": {"thread_id": thread_id}},
                )
                results[agent] = {
                    "status": "waiting_hitl" if event_bus.get_ticket_state(tid)["pending_hitl"] else "completed",
                    "state": {k: v for k, v in (res or {}).items() if isinstance(v, (str, int, float, bool, type(None)))},
                }
            except Exception as exc:  # noqa: BLE001 - one agent must not break the plan
                results[agent] = {"status": "error", "reason": str(exc)}
                event_bus.publish(
                    AgentEvent(tid, "supervisor", "run_agents", "error", f"{agent} Agent 执行异常: {exc}")
                )
        return {"results": results}

    async def summarize(state: SupervisorState) -> dict[str, Any]:
        tid = int(state["ticket_id"])
        plan_list = state.get("plan") or []
        results = state.get("results") or {}
        if not plan_list:
            return {"summary": "无需编排"}

        rows = "".join(
            f"<li><strong>{agent}</strong>：{info.get('status')}"
            + (f"（{info.get('reason')}）" if info.get("reason") else "")
            + "</li>"
            for agent, info in results.items()
        )
        note_html = (
            "<p><strong>🧭 [AI Supervisor 编排结果]</strong></p>"
            f"<p>编排计划：{'、'.join(plan_list)}</p>"
            f"<p>规划依据：{state.get('plan_reason', '')}</p>"
            f"<ul>{rows}</ul>"
        )
        await glpi.add_followup(tid, note_html, is_private=True)
        summary = f"已完成编排：{'、'.join(plan_list)}"
        event_bus.publish(
            AgentEvent(tid, "supervisor", "summarize", "completed", summary, {"results": results})
        )
        return {"summary": summary}

    builder = StateGraph(SupervisorState)
    builder.add_node("load_ticket", load_ticket)
    builder.add_node("plan", plan)
    builder.add_node("run_agents", run_agents)
    builder.add_node("summarize", summarize)

    builder.add_edge(START, "load_ticket")
    builder.add_edge("load_ticket", "plan")
    builder.add_edge("plan", "run_agents")
    builder.add_edge("run_agents", "summarize")
    builder.add_edge("summarize", END)

    return builder.compile()
