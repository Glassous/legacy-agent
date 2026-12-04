from __future__ import annotations

from typing import Any, TypedDict
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.config import settings
from app.event_bus import AgentEvent, event_bus
from app.glpi_client import GLPIClient, strip_html
from app.knowledge import KnowledgeIndex
from app.llm import invoke_json_llm


class TriageState(TypedDict, total=False):
    ticket_id: int
    thread_id: str
    title: str
    content: str
    kb_hits: list[dict[str, Any]]
    cmdb_hits: list[dict[str, Any]]
    target_group: str
    target_category: str
    priority: int
    confidence: float
    rationale: str
    approved: bool
    applied: bool


def _heuristic_triage(title: str, content: str, kb_hits: list[dict], cmdb_hits: list[dict]) -> dict[str, Any]:
    text = f"{title} {content}".lower()
    if any(k in text for k in ["vpn", "809", "防火墙", "出口", "reset", "白名单", "端口", "wi-fi", "wifi", "dns", "堡垒机", "mfa"]):
        return {
            "target_group": "网络与信息安全组",
            "target_category": "网络与VPN" if "mfa" not in text else "账号与权限",
            "priority": 4 if "防火墙" in text or "8443" in text else 3,
            "confidence": 0.91,
            "rationale": "语义识别到网络连通性/出口策略/安全接入特征，命中网络与信息安全组职责边界。",
        }
    if any(k in text for k in ["mysql", "redis", "clickhouse", "慢查询", "连接池", "只读", "从库", "主库", "锁表", "db"]):
        return {
            "target_group": "数据库运维组",
            "target_category": "账号与权限" if "权限" in text or "只读" in text else "数据库与存储",
            "priority": 5 if "主库" in text or "连接" in text else 3,
            "confidence": 0.92,
            "rationale": "语义识别到数据库性能/锁等待或只读库权限诉求，归属数据库运维组。",
        }
    if any(k in text for k in ["504", "502", "oom", "pod", "k8s", "erp", "gitlab", "容器", "超时", "gc", "重启"]):
        return {
            "target_group": "应用SRE与中间件组",
            "target_category": "应用系统故障",
            "priority": 4,
            "confidence": 0.90,
            "rationale": "语义识别到微服务/容器/网关超时特征，归属应用SRE与中间件组。",
        }
    return {
        "target_group": "IT服务台一线兜底组",
        "target_category": "终端设备与办公软件",
        "priority": 2,
        "confidence": 0.65,
        "rationale": "暂未命中高置信度专业运维域特征，建议由服务台调度员确认分派方向。",
    }


def build_triage_graph(glpi: GLPIClient, kb: KnowledgeIndex, checkpointer: Any):
    async def fetch_context(state: TriageState) -> dict[str, Any]:
        tid = state["ticket_id"]
        event_bus.publish(AgentEvent(tid, "triage", "fetch_context", "running", f"正在拉取工单 #{tid} 上下文与全量 CMDB/SOP 索引..."))
        await kb.sync(glpi)
        ticket = await glpi.get_ticket(tid)
        title = str(ticket.get("name", ""))
        content = strip_html(str(ticket.get("content", "")))
        return {"title": title, "content": content}

    async def retrieve_cmdb_kb(state: TriageState) -> dict[str, Any]:
        tid = state["ticket_id"]
        query = f"{state.get('title', '')} {state.get('content', '')}"
        kb_hits = kb.search_kb(query, top_k=3)
        cmdb_hits = kb.search_cmdb(query, top_k=2)
        event_bus.publish(
            AgentEvent(
                tid,
                "triage",
                "retrieve_cmdb_kb",
                "running",
                f"语义检索完成：匹配 {len(cmdb_hits)} 个 CMDB 资产，{len(kb_hits)} 篇 SOP。",
                {"cmdb_hits": cmdb_hits, "kb_hits": kb_hits},
            )
        )
        return {"kb_hits": kb_hits, "cmdb_hits": cmdb_hits}

    async def reason_routing(state: TriageState) -> dict[str, Any]:
        tid = state["ticket_id"]
        sys_prompt = (
            "你是企业 ITSM 语义分诊 Agent。根据工单标题、正文、CMDB 资产和 SOP，输出严格 JSON："
            '{"target_group": "IT服务台一线兜底组|网络与信息安全组|数据库运维组|应用SRE与中间件组", '
            '"target_category": "网络与VPN|数据库与存储|账号与权限|应用系统故障|终端设备与办公软件", '
            '"priority": 1-5, "confidence": 0.0-1.0, "rationale": "中文推理依据"}'
        )
        user_prompt = (
            f"标题: {state.get('title')}\n正文: {state.get('content')}\n"
            f"CMDB匹配: {state.get('cmdb_hits')}\nSOP匹配: {state.get('kb_hits')}"
        )
        llm_res = await invoke_json_llm(sys_prompt, user_prompt)
        decision = llm_res or _heuristic_triage(
            state.get("title", ""), state.get("content", ""), state.get("kb_hits", []), state.get("cmdb_hits", [])
        )
        event_bus.publish(
            AgentEvent(
                tid,
                "triage",
                "reason_routing",
                "running",
                f"分诊决策：{decision['target_group']}（置信度 {int(float(decision['confidence']) * 100)}%）",
                decision,
            )
        )
        return {
            "target_group": decision["target_group"],
            "target_category": decision["target_category"],
            "priority": int(decision.get("priority", 3)),
            "confidence": float(decision.get("confidence", 0.85)),
            "rationale": decision.get("rationale", ""),
        }

    async def gate_or_confirm(state: TriageState) -> dict[str, Any]:
        tid = state["ticket_id"]
        thread_id = state.get("thread_id", f"triage-{tid}")
        conf = float(state.get("confidence", 0.0))
        if conf >= settings.triage_auto_apply_threshold:
            return {"approved": True}

        card = {
            "graph": "triage",
            "title": "低置信度分诊需调度员确认",
            "summary": f"建议改派至【{state.get('target_group')}】/ 分类【{state.get('target_category')}】",
            "rationale": state.get("rationale", ""),
            "actions": ["approve", "reject"],
        }
        event_bus.set_pending_hitl(thread_id, tid, card)
        event_bus.publish(AgentEvent(tid, "triage", "gate_or_confirm", "waiting_hitl", "置信度低于阈值，等待人工确认分派...", card))
        resume_data = interrupt(card)
        event_bus.clear_pending_hitl(thread_id)
        approved = bool(resume_data.get("approved", False)) if isinstance(resume_data, dict) else False
        override_group = resume_data.get("target_group") if isinstance(resume_data, dict) else None
        out: dict[str, Any] = {"approved": approved}
        if override_group:
            out["target_group"] = override_group
        return out

    async def apply_routing(state: TriageState) -> dict[str, Any]:
        tid = state["ticket_id"]
        if not state.get("approved", False):
            event_bus.publish(AgentEvent(tid, "triage", "apply_routing", "completed", "人工已驳回自动分派，维持原工单状态。"))
            return {"applied": False}

        gid = kb.find_group_id(state.get("target_group", ""))
        cid = kb.find_category_id(state.get("target_category", ""))
        update_fields: dict[str, Any] = {}
        if gid:
            update_fields["_groups_id_assign"] = gid
        if cid:
            update_fields["itilcategories_id"] = cid
        if state.get("priority"):
            update_fields["priority"] = state["priority"]

        if update_fields:
            await glpi.update_ticket(tid, update_fields)

        cmdb_hits = state.get("cmdb_hits") or []
        linked_asset_text = "无"
        if cmdb_hits:
            top_asset = cmdb_hits[0]
            try:
                await glpi.link_item_to_ticket(tid, top_asset["itemtype"], int(top_asset["id"]))
                linked_asset_text = f"{top_asset['name']} ({top_asset['serial']})"
            except Exception:
                linked_asset_text = f"{top_asset['name']} (关联已存在或跳过)"

        kb_names = "、".join(k["name"] for k in (state.get("kb_hits") or [])) or "暂无直接匹配"
        note_html = (
            f"<p><strong>🤖 [AI 语义分诊 Agent 已执行自动路由]</strong></p>"
            f"<ul>"
            f"<li><strong>分派处理组</strong>：{state.get('target_group')}（置信度 {int(float(state.get('confidence', 0))*100)}%）</li>"
            f"<li><strong>ITIL 分类</strong>：{state.get('target_category')}</li>"
            f"<li><strong>自动关联 CMDB 资产</strong>：{linked_asset_text}</li>"
            f"<li><strong>参考 SOP</strong>：{kb_names}</li>"
            f"<li><strong>推理依据</strong>：{state.get('rationale')}</li>"
            f"</ul>"
        )
        await glpi.add_followup(tid, note_html, is_private=True)
        event_bus.publish(
            AgentEvent(
                tid,
                "triage",
                "apply_routing",
                "completed",
                f"已写回 GLPI：分派至【{state.get('target_group')}】并写入分诊轨迹。",
                {"target_group": state.get("target_group"), "linked_asset": linked_asset_text},
            )
        )
        return {"applied": True}

    builder = StateGraph(TriageState)
    builder.add_node("fetch_context", fetch_context)
    builder.add_node("retrieve_cmdb_kb", retrieve_cmdb_kb)
    builder.add_node("reason_routing", reason_routing)
    builder.add_node("gate_or_confirm", gate_or_confirm)
    builder.add_node("apply_routing", apply_routing)

    builder.add_edge(START, "fetch_context")
    builder.add_edge("fetch_context", "retrieve_cmdb_kb")
    builder.add_edge("retrieve_cmdb_kb", "reason_routing")
    builder.add_edge("reason_routing", "gate_or_confirm")
    builder.add_edge("gate_or_confirm", "apply_routing")
    builder.add_edge("apply_routing", END)

    return builder.compile(checkpointer=checkpointer)
