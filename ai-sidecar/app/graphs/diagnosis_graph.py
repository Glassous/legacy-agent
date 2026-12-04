from __future__ import annotations

from typing import Any, TypedDict
from langgraph.graph import END, START, StateGraph

from app.event_bus import AgentEvent, event_bus
from app.glpi_client import GLPIClient, strip_html
from app.knowledge import KnowledgeIndex
from app.llm import invoke_json_llm


class DiagnosisState(TypedDict, total=False):
    ticket_id: int
    title: str
    content: str
    linked_items: list[dict[str, Any]]
    similar_tickets: list[dict[str, Any]]
    kb_hits: list[dict[str, Any]]
    diagnosis_summary: str
    checklist: list[str]
    safety_redlines: list[str]


def _heuristic_diagnosis(
    title: str,
    content: str,
    kb_hits: list[dict[str, Any]],
    similar_tickets: list[dict[str, Any]],
) -> dict[str, Any]:
    text = f"{title} {content}".lower()
    redlines: list[str] = []
    checklist: list[str] = []

    if "mysql" in text or "连接" in text or "锁" in text:
        redlines.append("【SOP-02 红线】严禁未经审批直接重启生产主库（CI-DB-001）！")
        checklist = [
            "执行 SHOW FULL PROCESSLIST; 定位阻塞超过 15 秒的未提交长事务",
            "查询 information_schema.innodb_trx 核对事务发起方与影响范围",
            "确认非核心支付事务后使用 KILL <thread_id>; 释放连接池",
        ]
    elif "504" in text or "gc" in text or "oom" in text or "pod" in text:
        redlines.append("【SOP-03/05 红线】勿直接暴力扩容掩盖内存泄漏，需核对 JVM -Xmx 与容器 Limit 比例（65%~70%）。")
        checklist = [
            "检查 erp-report-svc-01 Nginx upstream_response_time 与 JVM FullGC 频次",
            "若为 K8s Pod，执行 kubectl describe pod 确认是否为 Exit Code 137 (OOMKilled)",
            "临时引导财务按周分批导出（单批 < 800 张）或开启 SRE 离线导出通道",
        ]
    elif "vpn" in text or "809" in text or "reset" in text or "防火墙" in text:
        redlines.append("【SOP-07 红线】禁止开通 ANY 目标端口或无有效期白名单。")
        checklist = [
            "核对源 IP、目标 IP/端口、协议与有效期五元组是否完整",
            "若为居家 809 报错，引导用户关闭本地代理并检查家庭宽带 IPv6/UDP 封装",
            "在 fw-bj-core-01 验证出口策略与 NAT 会话表",
        ]
    else:
        checklist = [
            "核对关联 CMDB 资产最近变更记录与监控指标",
            "参考历史同类已关闭工单处置方案进行根因复现",
        ]

    summary = f"已结合 {len(kb_hits)} 篇 SOP 与 {len(similar_tickets)} 条历史相似工单生成排障检查单。"
    return {
        "diagnosis_summary": summary,
        "checklist": checklist,
        "safety_redlines": redlines,
    }


def build_diagnosis_graph(glpi: GLPIClient, kb: KnowledgeIndex, checkpointer: Any):
    async def gather_evidence(state: DiagnosisState) -> dict[str, Any]:
        tid = state["ticket_id"]
        event_bus.publish(AgentEvent(tid, "diagnosis", "gather_evidence", "running", f"正在拉取工单 #{tid} 关联 CMDB 资产、相似历史工单及 SOP..."))
        await kb.sync(glpi)
        ticket = await glpi.get_ticket(tid)
        title = str(ticket.get("name", ""))
        content = strip_html(str(ticket.get("content", "")))
        linked = await glpi.get_ticket_items(tid)
        query = f"{title} {content}"
        kb_hits = kb.search_kb(query, top_k=3)
        similar = kb.search_similar_tickets(query, exclude_id=tid, top_k=2)
        return {
            "title": title,
            "content": content,
            "linked_items": linked,
            "kb_hits": kb_hits,
            "similar_tickets": similar,
        }

    async def analyze_root_cause(state: DiagnosisState) -> dict[str, Any]:
        tid = state["ticket_id"]
        sys_prompt = (
            "你是企业级 SRE/DBA 排障诊断副驾驶 Agent。根据工单、CMDB、相似工单与 SOP 输出严格 JSON："
            '{"diagnosis_summary": "一句话根因研判", "checklist": ["步骤1", "步骤2"], "safety_redlines": ["红线警告"]}'
        )
        user_prompt = (
            f"工单: {state.get('title')} - {state.get('content')}\n"
            f"关联资产: {state.get('linked_items')}\n"
            f"SOP: {state.get('kb_hits')}\n"
            f"历史相似工单: {state.get('similar_tickets')}"
        )
        llm_res = await invoke_json_llm(sys_prompt, user_prompt)
        res = llm_res or _heuristic_diagnosis(
            state.get("title", ""),
            state.get("content", ""),
            state.get("kb_hits", []),
            state.get("similar_tickets", []),
        )
        event_bus.publish(
            AgentEvent(
                tid,
                "diagnosis",
                "analyze_root_cause",
                "running",
                res["diagnosis_summary"],
                res,
            )
        )
        return res

    async def write_diagnosis_note(state: DiagnosisState) -> dict[str, Any]:
        tid = state["ticket_id"]
        steps_html = "".join(f"<li>{s}</li>" for s in state.get("checklist", []))
        redlines_html = "".join(
            f"<li style='color:#b91c1c;font-weight:bold;'>⚠️ {r}</li>"
            for r in state.get("safety_redlines", [])
        )
        similar_html = ", ".join(
            f"#{t['id']} {t['name']}" for t in state.get("similar_tickets", [])
        ) or "无"
        note_html = (
            f"<p><strong>🩺 [AI 排障诊断副驾驶 - 根因与检查单]</strong></p>"
            f"<p>{state.get('diagnosis_summary')}</p>"
            f"<p><strong>建议排查步骤：</strong></p><ol>{steps_html}</ol>"
            + (f"<p><strong>安全操作红线：</strong></p><ul>{redlines_html}</ul>" if redlines_html else "")
            + f"<p><strong>历史相似案例参考：</strong>{similar_html}</p>"
        )
        await glpi.add_followup(tid, note_html, is_private=True)
        event_bus.publish(
            AgentEvent(
                tid,
                "diagnosis",
                "write_diagnosis_note",
                "completed",
                "排障诊断检查单与红线警告已写入工单私有技术笔记。",
                {
                    "checklist": state.get("checklist", []),
                    "safety_redlines": state.get("safety_redlines", []),
                    "similar_tickets": state.get("similar_tickets", []),
                },
            )
        )
        return {}

    builder = StateGraph(DiagnosisState)
    builder.add_node("gather_evidence", gather_evidence)
    builder.add_node("analyze_root_cause", analyze_root_cause)
    builder.add_node("write_diagnosis_note", write_diagnosis_note)

    builder.add_edge(START, "gather_evidence")
    builder.add_edge("gather_evidence", "analyze_root_cause")
    builder.add_edge("analyze_root_cause", "write_diagnosis_note")
    builder.add_edge("write_diagnosis_note", END)
    return builder.compile(checkpointer=checkpointer)
