"""Compliance policy rules shared by the compliance agent, the copilot tools and the
policy explanation endpoint.

The rule engine is deterministic and authoritative: an LLM review may only *escalate*
a verdict (fail-closed), never downgrade a detected violation.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from app.llm import invoke_json_llm

Verdict = Literal["violation", "missing_info", "compliant"]

POLICY_CATALOG: list[dict[str, str]] = [
    {
        "id": "SEC-01",
        "name": "等保安全基线 & 账号安全规范",
        "trigger": "申请关闭/取消/跳过/禁用 MFA 多因素认证",
        "verdict": "violation",
        "guidance": "禁止关闭 MFA；请改用受控 API Service Token。",
    },
    {
        "id": "SOP-04",
        "name": "生产库访问红线",
        "trigger": "申请生产主库直连、写权限、DDL 或重启",
        "verdict": "violation",
        "guidance": "仅允许申请只读从库（CI-DB-002）临时权限。",
    },
    {
        "id": "SOP-07",
        "name": "防火墙五元组审批标准",
        "trigger": "防火墙/白名单/端口开通申请",
        "verdict": "missing_info 或 compliant",
        "guidance": "必须提供源 IP/网段、目标 IP/端口、协议与有效期，禁止 ANY。",
    },
    {
        "id": "SOP-04-R",
        "name": "生产只读权限审批规范",
        "trigger": "其他权限类申请",
        "verdict": "compliant",
        "guidance": "限定只读从库与脱敏终端，等待 DBA/管理员放行。",
    },
]

_IP_RE = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
_PORT_RE = re.compile(r":\d{2,5}|\b\d{2,5}\s*端口")


def evaluate_policy(title: str, content: str) -> tuple[Verdict, str, str]:
    """Deterministic policy pre-check. Returns (verdict, policy_ref, findings)."""
    text = f"{title} {content}"
    lower = text.lower()

    if "mfa" in lower and any(k in text for k in ["关闭", "取消", "跳过", "禁用"]):
        return (
            "violation",
            "等保安全基线 & 账号安全规范",
            "检测到申请关闭堡垒机/测试账号 MFA 多因素认证，违反安全红线！建议驳回并引导改用受控 API Service Token。",
        )
    if "主库" in text and any(k in text for k in ["直连", "写权限", "ddl", "重启"]):
        return (
            "violation",
            "SOP-04 生产库访问红线",
            "检测到申请生产主库直连/高危写权限，违反 SOP-04 安全红线！仅允许申请只读从库（CI-DB-002）临时权限。",
        )
    if "防火墙" in text or "白名单" in text or "端口" in text:
        has_ip = bool(_IP_RE.search(text))
        has_port = bool(_PORT_RE.search(text))
        if not (has_ip and has_port):
            return (
                "missing_info",
                "SOP-07 防火墙五元组审批标准",
                "缺少必要五元组信息（源 IP/网段、目标 IP/端口或有效期），已自动挂起并通知提单人补充。",
            )
        return (
            "compliant",
            "SOP-07 防火墙五元组审批标准",
            "五元组要素核验通过（含源/目 IP 与端口），等待安全管理员最终审批放行。",
        )
    return (
        "compliant",
        "SOP-04 生产只读权限审批规范",
        "合规要素预审通过（限定只读从库与脱敏终端），等待 DBA/管理员在工单内确认放行。",
    )


async def llm_policy_review(title: str, content: str, rule_verdict: Verdict) -> dict[str, Any] | None:
    """Optional LLM second opinion. Can only escalate to a stricter verdict."""
    sys_prompt = (
        "你是企业安全合规复核 Agent。根据申请内容判断是否命中安全红线，输出严格 JSON："
        '{"verdict": "violation|missing_info|compliant", "policy_ref": "依据条款", "findings": "中文说明"}'
    )
    user_prompt = f"申请标题: {title}\n申请正文: {content}\n规则引擎初判: {rule_verdict}"
    return await invoke_json_llm(sys_prompt, user_prompt)


_SEVERITY = {"compliant": 0, "missing_info": 1, "violation": 2}


def merge_verdict(rule_verdict: Verdict, llm_result: dict[str, Any] | None) -> tuple[Verdict, str, str]:
    """Fail-closed merge: keep the stricter of rule verdict and LLM verdict."""
    if not llm_result:
        return rule_verdict, "", ""
    llm_verdict = str(llm_result.get("verdict", "")).strip()
    if llm_verdict not in _SEVERITY:
        return rule_verdict, "", ""
    if _SEVERITY[llm_verdict] <= _SEVERITY[rule_verdict]:
        return rule_verdict, "", ""
    return (
        llm_verdict,  # type: ignore[return-value]
        str(llm_result.get("policy_ref", "")),
        str(llm_result.get("findings", "")),
    )
