from __future__ import annotations

from typing import Any, TypedDict
from langgraph.graph import END, START, StateGraph

from app.glpi_client import GLPIClient
from app.knowledge import KnowledgeIndex
from app.llm import invoke_json_llm


class PreFlightState(TypedDict, total=False):
    title: str
    content: str
    kb_hits: list[dict[str, Any]]
    similar_tickets: list[dict[str, Any]]
    should_deflect: bool
    self_heal_steps: list[str]
    summary: str


def _heuristic_preflight(
    title: str, content: str, kb_hits: list[dict[str, Any]]
) -> dict[str, Any]:
    text = f"{title} {content}".lower()
    if "809" in text or "vpn" in text:
        return {
            "should_deflect": True,
            "summary": "检测到 VPN 远程拨号（809）常见问题，85% 可通过以下步骤 2 分钟内自愈：",
            "self_heal_steps": [
                "关闭本地代理软件（Clash/Shadowrocket 等全局/TUN 模式）后重新拨号",
                "确认家庭宽带未拦截 UDP 500/4500 或切换手机热点验证",
                "若仍报错 809，点击【仍需提交】系统将自动附上以上排查记录并直达网络安全组",
            ],
        }
    if "wi-fi" in text or "wifi" in text or "掉线" in text:
        return {
            "should_deflect": True,
            "summary": "检测到办公区 Wi-Fi 频繁掉线问题，通常由 802.1X 设备证书过期引起：",
            "self_heal_steps": [
                "打开系统设置 -> 描述文件，检查 UniOps-Corp 企业证书是否已过期（有效期 1 年）",
                "忘记 UniOps-Corp-5G 网络后重新使用域账号认证连接",
            ],
        }
    if "504" in text or "导出" in text:
        return {
            "should_deflect": True,
            "summary": "检测到 ERP 批量导出超时（504）已知限制：",
            "self_heal_steps": [
                "单次导出超过 2,000 张专票会触发 60s 网关超时，请按周分批导出（单批 < 800 张）",
                "如需全月全量包，请点击【仍需提交】由 SRE 后台离线生成",
            ],
        }
    if kb_hits:
        return {
            "should_deflect": True,
            "summary": f"为您匹配到标准指引《{kb_hits[0]['name']}》，建议先核对以下要点：",
            "self_heal_steps": [kb_hits[0]["snippet"]],
        }
    return {
        "should_deflect": False,
        "summary": "未命中已知自愈场景，可直接提交工单，AI 分诊 Agent 将自动为您路由至对应专家组。",
        "self_heal_steps": [],
    }


def build_preflight_graph(glpi: GLPIClient, kb: KnowledgeIndex):
    async def retrieve_sop(state: PreFlightState) -> dict[str, Any]:
        await kb.sync(glpi)
        query = f"{state.get('title', '')} {state.get('content', '')}"
        kb_hits = kb.search_kb(query, top_k=2)
        similar = kb.search_similar_tickets(query, top_k=2)
        return {"kb_hits": kb_hits, "similar_tickets": similar}

    async def format_deflection(state: PreFlightState) -> dict[str, Any]:
        sys_prompt = (
            "你是企业自助提单前置自愈 Agent。根据用户草稿与匹配 SOP，判断是否可自愈拦截，输出严格 JSON："
            '{"should_deflect": true|false, "summary": "一句话提示", "self_heal_steps": ["自愈步骤1", "步骤2"]}'
        )
        user_prompt = (
            f"草稿标题: {state.get('title')}\n草稿正文: {state.get('content')}\n"
            f"SOP: {state.get('kb_hits')}\n历史工单: {state.get('similar_tickets')}"
        )
        llm_res = await invoke_json_llm(sys_prompt, user_prompt)
        res = llm_res or _heuristic_preflight(
            state.get("title", ""), state.get("content", ""), state.get("kb_hits", [])
        )
        return res

    builder = StateGraph(PreFlightState)
    builder.add_node("retrieve_sop", retrieve_sop)
    builder.add_node("format_deflection", format_deflection)
    builder.add_edge(START, "retrieve_sop")
    builder.add_edge("retrieve_sop", "format_deflection")
    builder.add_edge("format_deflection", END)
    return builder.compile()
