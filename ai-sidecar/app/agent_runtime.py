"""ReAct-style tool-calling loop used by the copilot agent.

The model may only act through :mod:`app.tools`; authorization, audit and write-action
confirmation are enforced by the tool layer, not by the prompt.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from app.config import settings
from app.guardrails import redact_secrets
from app.llm import get_chat_model, has_live_llm
from app.tools import ToolContext, execute_tool, openai_tools


class LLMNotConfigured(Exception):
    """Raised when an agent that requires a live LLM is invoked without one."""


class AgentError(Exception):
    """Raised when the tool-calling loop fails."""


@dataclass
class AgentResult:
    answer: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    pending_actions: list[dict[str, Any]] = field(default_factory=list)
    iterations: int = 0
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "tool_calls": self.tool_calls,
            "pending_actions": self.pending_actions,
            "iterations": self.iterations,
            "truncated": self.truncated,
        }


def _history_to_messages(history: list[dict[str, Any]]) -> list[Any]:
    messages: list[Any] = []
    for turn in history[-settings.chat_history_turns :]:
        content = str(turn.get("content", ""))
        if not content:
            continue
        if turn.get("role") == "user":
            messages.append(HumanMessage(content=content))
        else:
            messages.append(AIMessage(content=content))
    return messages


async def run_tool_calling_agent(
    *,
    ctx: ToolContext,
    system_prompt: str,
    question: str,
    history: list[dict[str, Any]] | None = None,
    max_iterations: int | None = None,
    model: Any | None = None,
) -> AgentResult:
    if model is None and not has_live_llm():
        raise LLMNotConfigured(
            "AI 助手需要配置 LLM_API_KEY 后才能使用（当前未配置在线模型）。"
        )

    limit = max_iterations or settings.chat_max_tool_iterations
    llm = model or get_chat_model()
    bound = llm.bind_tools(openai_tools())

    messages: list[Any] = [SystemMessage(content=system_prompt)]
    messages.extend(_history_to_messages(history or []))
    messages.append(HumanMessage(content=question))

    tool_calls: list[dict[str, Any]] = []
    pending_actions: list[dict[str, Any]] = []

    for iteration in range(1, limit + 1):
        try:
            ai_message = await bound.ainvoke(messages)
        except Exception as exc:  # noqa: BLE001 - surfaced to the caller
            raise AgentError(f"模型调用失败：{exc}") from exc
        messages.append(ai_message)

        calls = list(getattr(ai_message, "tool_calls", None) or [])
        if not calls:
            answer = str(ai_message.content or "").strip()
            return AgentResult(
                answer=redact_secrets(answer) or "（模型未返回内容）",
                tool_calls=tool_calls,
                pending_actions=pending_actions,
                iterations=iteration,
            )

        for call in calls:
            name = str(call.get("name") or "")
            args = call.get("args") if isinstance(call.get("args"), dict) else {}
            result = await execute_tool(ctx, name, args)
            tool_calls.append({"name": name, "args": args, "result": result})
            if isinstance(result, dict) and result.get("status") == "pending_confirmation":
                action = result.get("action")
                if isinstance(action, dict):
                    pending_actions.append(action)
            messages.append(
                ToolMessage(
                    content=json.dumps(result, ensure_ascii=False)[:6000],
                    tool_call_id=str(call.get("id") or name),
                    name=name,
                )
            )

    # Iteration budget exhausted: ask for a final answer without tools.
    messages.append(
        SystemMessage(content="工具调用次数已达上限，请基于已有工具结果直接给出最终回答，不要再调用工具。")
    )
    try:
        final = await llm.ainvoke(messages)
        answer = str(final.content or "").strip()
    except Exception as exc:  # noqa: BLE001
        raise AgentError(f"模型调用失败：{exc}") from exc

    return AgentResult(
        answer=redact_secrets(answer) or "（已达到工具调用上限，未能生成完整回答）",
        tool_calls=tool_calls,
        pending_actions=pending_actions,
        iterations=limit,
        truncated=True,
    )
