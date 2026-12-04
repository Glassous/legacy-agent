"""Operational agents: SLA watch, duplicate/major-incident correlation, closure quality
and the ops report. All of them are read-first; writes require an explicit flag."""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.event_bus import AgentEvent, event_bus
from app.glpi_client import GLPIClient, strip_html
from app.knowledge import KnowledgeIndex, _cosine_score
from app.llm import invoke_json_llm
from app.sla import OPEN_STATUSES, STATUS_LABELS, evaluate_sla


class OpsState(TypedDict, total=False):
    kind: str
    escalate: bool
    tickets: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    metrics: dict[str, Any]
    summary: str


async def collect_metrics(glpi: GLPIClient, kb: KnowledgeIndex) -> dict[str, Any]:
    await kb.sync(glpi)
    tickets = await glpi.list_items("Ticket", limit=200)
    by_status: dict[str, int] = {}
    by_priority: dict[str, int] = {}
    sla_states: dict[str, int] = {}
    for ticket in tickets:
        status_label = STATUS_LABELS.get(int(ticket.get("status") or 0), "未知")
        by_status[status_label] = by_status.get(status_label, 0) + 1
        prio = str(int(ticket.get("priority") or 0))
        by_priority[prio] = by_priority.get(prio, 0) + 1
        state = evaluate_sla(ticket)["state"]
        sla_states[state] = sla_states.get(state, 0) + 1
    return {
        "total_tickets": len(tickets),
        "by_status": by_status,
        "by_priority": by_priority,
        "sla_states": sla_states,
        "kb_articles": len(kb.kb_items),
        "cmdb_assets": len(kb.computers) + len(kb.network_equipments),
    }


def build_sla_graph(glpi: GLPIClient, kb: KnowledgeIndex):
    async def collect(state: OpsState) -> dict[str, Any]:
        tickets = await glpi.list_items("Ticket", limit=200)
        open_tickets = [t for t in tickets if int(t.get("status") or 0) in OPEN_STATUSES]
        return {"tickets": open_tickets}

    async def evaluate(state: OpsState) -> dict[str, Any]:
        findings = []
        for ticket in state.get("tickets") or []:
            sla = evaluate_sla(ticket)
            if sla["state"] in ("at_risk", "breached"):
                findings.append(
                    {
                        "ticket_id": sla["ticket_id"],
                        "name": str(ticket.get("name", "")),
                        "state": sla["state"],
                        "remaining_hours": sla["remaining_hours"],
                        "deadline": sla["deadline"],
                        "priority": sla["priority"],
                    }
                )
        findings.sort(key=lambda f: (f["state"] != "breached", f["remaining_hours"] or 0))
        return {"findings": findings}

    async def notify(state: OpsState) -> dict[str, Any]:
        findings = state.get("findings") or []
        escalate = bool(state.get("escalate"))
        for finding in findings:
            tid = int(finding["ticket_id"])
            label = "已超时" if finding["state"] == "breached" else "即将超时"
            message = (
                f"SLA {label}：剩余 {finding['remaining_hours']} 小时"
                f"（优先级 {finding['priority']}，截止 {finding['deadline']}）"
            )
            event_bus.publish(
                AgentEvent(tid, "ops_sla", "notify", "completed", message, finding)
            )
            if escalate and finding["state"] == "breached":
                await glpi.add_followup(
                    tid,
                    f"<p><strong>⏰ [AI SLA 预警]</strong> {message}</p>",
                    is_private=True,
                )
        summary = f"SLA 扫描完成：{len(findings)} 个工单需要关注"
        event_bus.publish(AgentEvent(0, "ops_sla", "scan", "completed", summary, {"findings": findings}))
        return {"summary": summary}

    builder = StateGraph(OpsState)
    builder.add_node("collect", collect)
    builder.add_node("evaluate", evaluate)
    builder.add_node("notify", notify)
    builder.add_edge(START, "collect")
    builder.add_edge("collect", "evaluate")
    builder.add_edge("evaluate", "notify")
    builder.add_edge("notify", END)
    return builder.compile()


def build_duplicate_graph(glpi: GLPIClient, kb: KnowledgeIndex, threshold: float = 0.35):
    async def collect(state: OpsState) -> dict[str, Any]:
        await kb.sync(glpi)
        tickets = await glpi.list_items("Ticket", limit=200)
        open_tickets = [t for t in tickets if int(t.get("status") or 0) in OPEN_STATUSES]
        return {"tickets": open_tickets}

    async def cluster(state: OpsState) -> dict[str, Any]:
        tickets = state.get("tickets") or []
        docs = {
            int(t.get("id") or 0): f"{t.get('name', '')} {strip_html(str(t.get('content', '')))}"
            for t in tickets
        }
        ids = sorted(docs)
        findings: list[dict[str, Any]] = []
        seen: set[int] = set()
        for i, primary in enumerate(ids):
            if primary in seen:
                continue
            group = []
            for other in ids[i + 1 :]:
                score = _cosine_score(docs[primary], docs[other])
                if score >= threshold:
                    group.append({"ticket_id": other, "score": round(score, 3)})
            if group:
                seen.update(int(g["ticket_id"]) for g in group)
                findings.append(
                    {
                        "primary_ticket_id": primary,
                        "primary_name": str(
                            next((t.get("name", "") for t in tickets if int(t.get("id") or 0) == primary), "")
                        ),
                        "duplicates": group,
                    }
                )
        return {"findings": findings}

    async def report(state: OpsState) -> dict[str, Any]:
        findings = state.get("findings") or []
        for finding in findings:
            tid = int(finding["primary_ticket_id"])
            dupes = "、".join(f"#{d['ticket_id']}({d['score']})" for d in finding["duplicates"])
            event_bus.publish(
                AgentEvent(
                    tid,
                    "ops_duplicate",
                    "report",
                    "completed",
                    f"疑似重复/关联工单：{dupes}",
                    finding,
                )
            )
        summary = f"重复工单关联完成：发现 {len(findings)} 组疑似重复"
        event_bus.publish(
            AgentEvent(0, "ops_duplicate", "scan", "completed", summary, {"findings": findings})
        )
        return {"summary": summary}

    builder = StateGraph(OpsState)
    builder.add_node("collect", collect)
    builder.add_node("cluster", cluster)
    builder.add_node("report", report)
    builder.add_edge(START, "collect")
    builder.add_edge("collect", "cluster")
    builder.add_edge("cluster", "report")
    builder.add_edge("report", END)
    return builder.compile()


def build_closure_quality_graph(glpi: GLPIClient, kb: KnowledgeIndex):
    async def collect(state: OpsState) -> dict[str, Any]:
        await kb.sync(glpi)
        tickets = await glpi.list_items("Ticket", limit=200)
        closed = [t for t in tickets if int(t.get("status") or 0) in (5, 6)]
        return {"tickets": closed}

    async def score(state: OpsState) -> dict[str, Any]:
        findings = []
        for ticket in state.get("tickets") or []:
            tid = int(ticket.get("id") or 0)
            title = str(ticket.get("name", ""))
            solutions = await glpi.get_ticket_solutions(tid)
            followups = await glpi.get_ticket_followups(tid)
            kb_hits = kb.search_kb(title, top_k=1)

            issues: list[str] = []
            points = 100
            if not solutions:
                issues.append("缺少解决方案记录")
                points -= 40
            if len(followups) == 0:
                issues.append("无处理过程跟进")
                points -= 20
            if not kb_hits:
                issues.append("未沉淀为知识库 SOP")
                points -= 20
            findings.append(
                {
                    "ticket_id": tid,
                    "name": title,
                    "score": max(points, 0),
                    "issues": issues,
                    "followups": len(followups),
                    "has_solution": bool(solutions),
                }
            )
        findings.sort(key=lambda f: f["score"])
        return {"findings": findings}

    async def report(state: OpsState) -> dict[str, Any]:
        findings = state.get("findings") or []
        for finding in findings:
            if finding["issues"]:
                event_bus.publish(
                    AgentEvent(
                        int(finding["ticket_id"]),
                        "ops_closure",
                        "report",
                        "completed",
                        f"结单质量 {finding['score']} 分：" + "；".join(finding["issues"]),
                        finding,
                    )
                )
        summary = f"结单质量检查完成：{len(findings)} 个已结工单，{sum(1 for f in findings if f['issues'])} 个待改进"
        event_bus.publish(
            AgentEvent(0, "ops_closure", "scan", "completed", summary, {"findings": findings})
        )
        return {"summary": summary}

    builder = StateGraph(OpsState)
    builder.add_node("collect", collect)
    builder.add_node("score", score)
    builder.add_node("report", report)
    builder.add_edge(START, "collect")
    builder.add_edge("collect", "score")
    builder.add_edge("score", "report")
    builder.add_edge("report", END)
    return builder.compile()


def build_ops_report_graph(glpi: GLPIClient, kb: KnowledgeIndex):
    async def collect_metrics_node(state: OpsState) -> dict[str, Any]:
        return {"metrics": await collect_metrics(glpi, kb)}

    async def narrate(state: OpsState) -> dict[str, Any]:
        metrics = state.get("metrics") or {}
        sys_prompt = (
            "你是 ITSM 运营分析 Agent。根据指标输出严格 JSON："
            '{"summary": "一句话结论", "risks": ["风险1"], "actions": ["建议1"]}'
        )
        llm_res = await invoke_json_llm(sys_prompt, f"运营指标: {metrics}")
        if llm_res:
            summary = str(llm_res.get("summary", ""))
            metrics = {**metrics, "risks": llm_res.get("risks", []), "actions": llm_res.get("actions", [])}
        else:
            summary = "未配置 LLM，仅返回原始指标（未生成风险与建议）"
        event_bus.publish(
            AgentEvent(0, "ops_report", "narrate", "completed", summary, {"metrics": metrics})
        )
        return {"metrics": metrics, "summary": summary}

    builder = StateGraph(OpsState)
    builder.add_node("collect_metrics", collect_metrics_node)
    builder.add_node("narrate", narrate)
    builder.add_edge(START, "collect_metrics")
    builder.add_edge("collect_metrics", "narrate")
    builder.add_edge("narrate", END)
    return builder.compile()
