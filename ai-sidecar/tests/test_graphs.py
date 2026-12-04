from __future__ import annotations

import hashlib
import hmac
from typing import Any

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.config import settings
from app.event_bus import event_bus
from app.graphs.compliance_graph import build_compliance_graph
from app.graphs.diagnosis_graph import build_diagnosis_graph
from app.graphs.distill_graph import build_distill_graph
from app.graphs.preflight_graph import build_preflight_graph
from app.graphs.triage_graph import build_triage_graph
from app.knowledge import KnowledgeIndex
from app.main import verify_glpi_signature


class FakeGLPIClient:
    def __init__(self) -> None:
        self.updated_tickets: list[tuple[int, dict[str, Any]]] = []
        self.followups: list[tuple[int, str, bool]] = []
        self.linked_items: list[tuple[int, str, int]] = []
        self.validations_updated: list[tuple[int, int, str]] = []
        self.created_kbs: list[tuple[str, str]] = []

    async def get_ticket(self, ticket_id: int) -> dict[str, Any]:
        tickets = {
            5: {
                "id": 5,
                "name": "研发本地访问第三方合作方测试地址一直被重置，怀疑出口策略阻断",
                "content": "<p>调用外部联调地址 api-sandbox.partner.com:8443 报 Connection reset</p>",
            },
            99: {
                "id": 99,
                "name": "新员工入职工位领用鼠标",
                "content": "<p>需要一个普通有线鼠标</p>",
            },
            2: {
                "id": 2,
                "name": "订单中心 MySQL 主库连接数飙升至 1980/2000",
                "content": "<p>HikariPool-1 - Connection is not available</p>",
            },
            3: {
                "id": 3,
                "name": "申请生产订单只读从库查询权限",
                "content": "<p>申请 mysql-order-replica-01 只读权限 7 天</p>",
            },
            10: {
                "id": 10,
                "name": "申请临时关闭堡垒机测试账号 MFA 校验",
                "content": "<p>觉得二次验证码麻烦，申请关闭 MFA</p>",
            },
        }
        return tickets.get(ticket_id, {"id": ticket_id, "name": "Test", "content": "Test"})

    async def get_ticket_followups(self, ticket_id: int) -> list[dict[str, Any]]:
        return [{"content": "<p>已通过 kubectl 确认 OOMKilled</p>"}]

    async def get_ticket_solutions(self, ticket_id: int) -> list[dict[str, Any]]:
        return [{"content": "<p>扩容容器内存至 4Gi 并调整 -Xmx2560m</p>"}]

    async def get_ticket_items(self, ticket_id: int) -> list[dict[str, Any]]:
        return [{"itemtype": "Computer", "items_id": 2}]

    async def get_ticket_validations(self, ticket_id: int) -> list[dict[str, Any]]:
        return [{"id": 77, "status": 2}]

    async def update_ticket(self, ticket_id: int, fields: dict[str, Any]) -> Any:
        self.updated_tickets.append((ticket_id, fields))
        return {"id": ticket_id}

    async def add_followup(self, ticket_id: int, content_html: str, *, is_private: bool = True) -> Any:
        self.followups.append((ticket_id, content_html, is_private))
        return {"id": 101}

    async def link_item_to_ticket(self, ticket_id: int, itemtype: str, items_id: int) -> Any:
        self.linked_items.append((ticket_id, itemtype, items_id))
        return {"id": 201}

    async def update_validation(self, validation_id: int, status: int, comment: str) -> Any:
        self.validations_updated.append((validation_id, status, comment))
        return {"id": validation_id}

    async def create_kb_item(self, name: str, answer_html: str, *, is_faq: bool = True) -> Any:
        self.created_kbs.append((name, answer_html))
        return {"id": 555}

    async def list_items(self, itemtype: str, limit: int = 100) -> list[dict[str, Any]]:
        if itemtype == "Group":
            return [
                {"id": 1, "name": "IT服务台一线兜底组"},
                {"id": 2, "name": "网络与信息安全组"},
                {"id": 3, "name": "数据库运维组"},
                {"id": 4, "name": "应用SRE与中间件组"},
            ]
        if itemtype == "ITILCategory":
            return [
                {"id": 10, "name": "网络与VPN"},
                {"id": 11, "name": "数据库与存储"},
                {"id": 12, "name": "账号与权限"},
                {"id": 13, "name": "应用系统故障"},
                {"id": 14, "name": "终端设备与办公软件"},
            ]
        if itemtype == "KnowbaseItem":
            return [
                {"id": 1, "name": "[SOP-01] VPN 809 排查", "answer": "<p>关闭本地代理</p>"},
                {"id": 2, "name": "[SOP-02] MySQL 连接池打满", "answer": "<p>严禁重启主库</p>"},
            ]
        if itemtype == "NetworkEquipment":
            return [{"id": 8, "name": "fw-bj-core-01", "serial": "CI-NET-002", "comment": "北京核心出口防火墙"}]
        if itemtype == "Ticket":
            return [{"id": 7, "name": "Pod OOMKilled 137", "content": "容器内存不足", "status": 5}]
        return []


@pytest.fixture(autouse=True)
def clean_bus():
    event_bus.reset()
    yield
    event_bus.reset()


def test_webhook_hmac_verification():
    body = b'{"event":"new","items_id":5}'
    ts = "1733300000"
    sig = hmac.new(
        settings.webhook_secret.encode("utf-8"),
        body + ts.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    assert verify_glpi_signature(body, ts, sig) is True
    assert verify_glpi_signature(body, ts, "bad_sig") is False


async def test_triage_auto_route_missed_rule():
    glpi = FakeGLPIClient()
    kb = KnowledgeIndex()
    graph = build_triage_graph(glpi, kb, MemorySaver())

    res = await graph.ainvoke(
        {"ticket_id": 5, "thread_id": "triage-5"},
        config={"configurable": {"thread_id": "triage-5"}},
    )
    assert res["applied"] is True
    assert res["target_group"] == "网络与信息安全组"
    assert glpi.updated_tickets[0][1]["_groups_id_assign"] == 2
    assert len(glpi.followups) == 1


async def test_triage_hitl_interrupt_and_resume():
    glpi = FakeGLPIClient()
    kb = KnowledgeIndex()
    graph = build_triage_graph(glpi, kb, MemorySaver())

    await graph.ainvoke(
        {"ticket_id": 99, "thread_id": "triage-99"},
        config={"configurable": {"thread_id": "triage-99"}},
    )
    state = event_bus.get_ticket_state(99)
    assert len(state["pending_hitl"]) == 1

    res = await graph.ainvoke(
        Command(resume={"approved": True, "target_group": "IT服务台一线兜底组"}),
        config={"configurable": {"thread_id": "triage-99"}},
    )
    assert res["applied"] is True
    assert event_bus.get_ticket_state(99)["pending_hitl"] == []


async def test_diagnosis_writes_redline_and_checklist():
    glpi = FakeGLPIClient()
    kb = KnowledgeIndex()
    graph = build_diagnosis_graph(glpi, kb, MemorySaver())

    res = await graph.ainvoke(
        {"ticket_id": 2},
        config={"configurable": {"thread_id": "diag-2"}},
    )
    assert any("严禁" in r for r in res["safety_redlines"])
    assert len(glpi.followups) == 1
    assert glpi.followups[0][2] is True  # private note


async def test_compliance_violation_and_hitl_reject():
    glpi = FakeGLPIClient()
    kb = KnowledgeIndex()
    graph = build_compliance_graph(glpi, kb, MemorySaver())

    await graph.ainvoke(
        {"ticket_id": 10, "thread_id": "comp-10"},
        config={"configurable": {"thread_id": "comp-10"}},
    )
    pending = event_bus.get_ticket_state(10)["pending_hitl"]
    assert len(pending) == 1
    assert pending[0]["verdict"] == "violation"

    await graph.ainvoke(
        Command(resume={"decision": "reject", "comment": "违反等保基线，已驳回"}),
        config={"configurable": {"thread_id": "comp-10"}},
    )
    assert glpi.validations_updated[0] == (77, 4, "违反等保基线，已驳回")


async def test_preflight_deflection():
    glpi = FakeGLPIClient()
    kb = KnowledgeIndex()
    graph = build_preflight_graph(glpi, kb)

    res = await graph.ainvoke({"title": "居家办公 VPN 报错 809", "content": "连不上公司内网"})
    assert res["should_deflect"] is True
    assert len(res["self_heal_steps"]) >= 2


async def test_distill_hitl_publish_kb():
    glpi = FakeGLPIClient()
    kb = KnowledgeIndex()
    graph = build_distill_graph(glpi, kb, MemorySaver())

    await graph.ainvoke(
        {"ticket_id": 7, "thread_id": "distill-7"},
        config={"configurable": {"thread_id": "distill-7"}},
    )
    assert len(event_bus.get_ticket_state(7)["pending_hitl"]) == 1

    res = await graph.ainvoke(
        Command(resume={"approved": True}),
        config={"configurable": {"thread_id": "distill-7"}},
    )
    assert res["kb_id"] == 555
    assert len(glpi.created_kbs) == 1
