from __future__ import annotations

from typing import Any, TypedDict
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.event_bus import AgentEvent, event_bus
from app.glpi_client import GLPIClient, strip_html
from app.knowledge import KnowledgeIndex
from app.llm import invoke_json_llm


class DistillState(TypedDict, total=False):
    ticket_id: int
    thread_id: str
    title: str
    sop_title: str
    sop_html: str
    duplicate_kb: list[dict[str, Any]]
    approved: bool
    kb_id: int | None


def build_distill_graph(glpi: GLPIClient, kb: KnowledgeIndex, checkpointer: Any):
    async def collect_timeline(state: DistillState) -> dict[str, Any]:
        tid = state["ticket_id"]
        event_bus.publish(AgentEvent(tid, "distill", "collect_timeline", "running", f"工单 #{tid} 已解决，正在汇总全量时间线与处置方案..."))
        await kb.sync(glpi)
        ticket = await glpi.get_ticket(tid)
        followups = await glpi.get_ticket_followups(tid)
        solutions = await glpi.get_ticket_solutions(tid)

        title = str(ticket.get("name", ""))
        content = strip_html(str(ticket.get("content", "")))
        notes = "\n".join(strip_html(str(f.get("content", ""))) for f in followups)
        sol_text = "\n".join(strip_html(str(s.get("content", ""))) for s in solutions)
        dups = kb.search_kb(f"{title} {sol_text}", top_k=2)

        sys_prompt = (
            "你是 ITSM 知识蒸馏 Agent。请将已解决工单提炼为标准化 SOP，输出严格 JSON："
            '{"sop_title": "[SOP-自动沉淀] ...", "sop_html": "<h3>故障现象</h3>...<h3>处置方案</h3>..."}'
        )
        user_prompt = f"标题: {title}\n描述: {content}\n过程记录: {notes}\n解决方案: {sol_text}"
        llm_res = await invoke_json_llm(sys_prompt, user_prompt)
        if llm_res and llm_res.get("sop_title"):
            sop_title = str(llm_res["sop_title"])
            sop_html = str(llm_res["sop_html"])
        else:
            sop_title = f"[SOP-自动沉淀] {title}"
            sop_html = (
                f"<h3>故障现象</h3><p>{content}</p>"
                f"<h3>排查过程摘要</h3><p>{notes or '详见原工单时间线'}</p>"
                f"<h3>标准处置方案</h3><p>{sol_text or '已验证恢复'}</p>"
            )

        return {
            "title": title,
            "sop_title": sop_title,
            "sop_html": sop_html,
            "duplicate_kb": dups,
        }

    async def await_publish_approval(state: DistillState) -> dict[str, Any]:
        tid = state["ticket_id"]
        thread_id = state.get("thread_id", f"distill-{tid}")
        card = {
            "graph": "distill",
            "title": "📚 结单知识沉淀：是否发布为企业 SOP？",
            "summary": f"已提炼草稿《{state.get('sop_title')}》",
            "sop_title": state.get("sop_title"),
            "duplicate_kb": state.get("duplicate_kb", []),
            "actions": ["approve", "reject"],
        }
        event_bus.set_pending_hitl(thread_id, tid, card)
        event_bus.publish(AgentEvent(tid, "distill", "await_publish_approval", "waiting_hitl", card["title"], card))
        resume_data = interrupt(card)
        event_bus.clear_pending_hitl(thread_id)
        approved = bool(resume_data.get("approved", False)) if isinstance(resume_data, dict) else False
        return {"approved": approved}

    async def publish_kb(state: DistillState) -> dict[str, Any]:
        tid = state["ticket_id"]
        if not state.get("approved", False):
            event_bus.publish(AgentEvent(tid, "distill", "publish_kb", "completed", "已取消沉淀，不写入知识库。"))
            return {"kb_id": None}

        res = await glpi.create_kb_item(state["sop_title"], state["sop_html"], is_faq=True)
        kb_id = res.get("id") if isinstance(res, dict) else None
        await kb.sync(glpi, force=True)
        await glpi.add_followup(
            tid,
            f"<p><strong>📚 [AI 知识蒸馏 Agent]</strong> 已将本工单处置经验正式沉淀至知识库：《{state['sop_title']}》</p>",
            is_private=True,
        )
        event_bus.publish(
            AgentEvent(tid, "distill", "publish_kb", "completed", f"已发布 SOP《{state['sop_title']}》至 GLPI 知识库。", {"kb_id": kb_id})
        )
        return {"kb_id": kb_id}

    builder = StateGraph(DistillState)
    builder.add_node("collect_timeline", collect_timeline)
    builder.add_node("await_publish_approval", await_publish_approval)
    builder.add_node("publish_kb", publish_kb)
    builder.add_edge(START, "collect_timeline")
    builder.add_edge("collect_timeline", "await_publish_approval")
    builder.add_edge("await_publish_approval", "publish_kb")
    builder.add_edge("publish_kb", END)
    return builder.compile(checkpointer=checkpointer)
