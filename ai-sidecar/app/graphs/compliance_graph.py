from __future__ import annotations

from typing import Any, Literal, TypedDict
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.event_bus import AgentEvent, event_bus
from app.glpi_client import GLPIClient, strip_html
from app.knowledge import KnowledgeIndex
from app.policy import evaluate_policy, llm_policy_review, merge_verdict


class ComplianceState(TypedDict, total=False):
    ticket_id: int
    thread_id: str
    title: str
    content: str
    verdict: Literal["violation", "missing_info", "compliant"]
    policy_ref: str
    findings: str
    decision: str  # approve | reject
    reviewer_comment: str


def _evaluate_policy(title: str, content: str) -> tuple[Literal["violation", "missing_info", "compliant"], str, str]:
    """Backwards-compatible alias for the shared deterministic rule engine."""
    return evaluate_policy(title, content)


def build_compliance_graph(glpi: GLPIClient, kb: KnowledgeIndex, checkpointer: Any):
    async def inspect_policy(state: ComplianceState) -> dict[str, Any]:
        tid = state["ticket_id"]
        event_bus.publish(AgentEvent(tid, "compliance", "inspect_policy", "running", f"正在对工单 #{tid} 执行安全合规基线与要素预审..."))
        ticket = await glpi.get_ticket(tid)
        title = str(ticket.get("name", ""))
        content = strip_html(str(ticket.get("content", "")))
        verdict, policy_ref, findings = evaluate_policy(title, content)

        # Optional LLM second opinion; fail-closed: it may only escalate the verdict.
        llm_result = await llm_policy_review(title, content, verdict)
        stricter, llm_ref, llm_findings = merge_verdict(verdict, llm_result)
        if stricter != verdict:
            verdict, policy_ref = stricter, llm_ref or policy_ref
            findings = f"{findings}｜LLM 复核升级：{llm_findings}"

        return {
            "title": title,
            "content": content,
            "verdict": verdict,
            "policy_ref": policy_ref,
            "findings": findings,
        }

    def route_after_policy(state: ComplianceState) -> str:
        return state.get("verdict", "compliant")

    async def handle_missing_info(state: ComplianceState) -> dict[str, Any]:
        tid = state["ticket_id"]
        await glpi.add_followup(
            tid,
            f"<p><strong>🛡️ [AI 合规预审 Agent - 待补充信息]</strong></p><p>{state.get('findings')}</p>",
            is_private=False,
        )
        event_bus.publish(
            AgentEvent(tid, "compliance", "handle_missing_info", "completed", state.get("findings", ""))
        )
        return {}

    async def await_human_approval(state: ComplianceState) -> dict[str, Any]:
        tid = state["ticket_id"]
        thread_id = state.get("thread_id", f"compliance-{tid}")
        is_violation = state.get("verdict") == "violation"
        card = {
            "graph": "compliance",
            "verdict": state.get("verdict"),
            "policy_ref": state.get("policy_ref"),
            "title": "⚠️ 命中安全红线：建议一键驳回" if is_violation else "✅ 合规预审通过：等待审批放行",
            "summary": state.get("findings", ""),
            "actions": ["reject", "approve"] if is_violation else ["approve", "reject"],
        }
        event_bus.set_pending_hitl(thread_id, tid, card)
        event_bus.publish(
            AgentEvent(tid, "compliance", "await_human_approval", "waiting_hitl", card["title"], card)
        )
        resume_data = interrupt(card)
        event_bus.clear_pending_hitl(thread_id)
        decision = "reject"
        comment = ""
        if isinstance(resume_data, dict):
            decision = str(resume_data.get("decision", "reject"))
            comment = str(resume_data.get("comment", ""))
        return {"decision": decision, "reviewer_comment": comment}

    async def execute_validation(state: ComplianceState) -> dict[str, Any]:
        tid = state["ticket_id"]
        decision = state.get("decision", "reject")
        is_approve = decision == "approve"
        # GLPI CommonITILValidation: 3 = ACCEPTED, 4 = REFUSED
        val_status = 3 if is_approve else 4
        comment = state.get("reviewer_comment") or (
            f"AI 合规预审通过并经人工确认批准（依据：{state.get('policy_ref')}）"
            if is_approve
            else f"已按合规预审建议驳回（依据：{state.get('policy_ref')}）"
        )

        validations = await glpi.get_ticket_validations(tid)
        for v in validations:
            if int(v.get("status", 0)) in (2, 1):  # WAITING / NONE
                await glpi.update_validation(int(v["id"]), val_status, comment)

        await glpi.add_followup(
            tid,
            f"<p><strong>🛡️ [AI 合规审批编排结果]</strong> {comment}</p>",
            is_private=False,
        )
        event_bus.publish(
            AgentEvent(
                tid,
                "compliance",
                "execute_validation",
                "completed",
                f"审批已{'批准放行' if is_approve else '驳回'}并写回 GLPI TicketValidation。",
                {"decision": decision, "comment": comment},
            )
        )
        return {}

    builder = StateGraph(ComplianceState)
    builder.add_node("inspect_policy", inspect_policy)
    builder.add_node("handle_missing_info", handle_missing_info)
    builder.add_node("await_human_approval", await_human_approval)
    builder.add_node("execute_validation", execute_validation)

    builder.add_edge(START, "inspect_policy")
    builder.add_conditional_edges(
        "inspect_policy",
        route_after_policy,
        {
            "missing_info": "handle_missing_info",
            "violation": "await_human_approval",
            "compliant": "await_human_approval",
        },
    )
    builder.add_edge("handle_missing_info", END)
    builder.add_edge("await_human_approval", "execute_validation")
    builder.add_edge("execute_validation", END)

    return builder.compile(checkpointer=checkpointer)
