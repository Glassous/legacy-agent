"""Conversational copilot agent: permission-aware, tool-calling, fully audited."""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.actions import ActionStore
from app.agent_runtime import AgentError, LLMNotConfigured, run_tool_calling_agent
from app.audit import OUTCOME_DENIED, OUTCOME_ERROR, AuditLog
from app.config import settings
from app.event_bus import TicketEventBus
from app.glpi_client import GLPIClient, strip_html
from app.guardrails import (
    REFUSAL_TEMPLATE,
    build_system_prompt,
    detect_injection,
    redact_secrets,
    sanitize_text,
    wrap_untrusted,
)
from app.identity import PermissionDenied, UserContext
from app.knowledge import KnowledgeIndex
from app.tools import TOOL_REGISTRY, ToolContext, require_ticket_read


class CopilotState(TypedDict, total=False):
    user: dict[str, Any]
    ticket_id: int | None
    question: str
    history: list[dict[str, Any]]
    ticket_context: str | None
    answer: str
    tool_calls: list[dict[str, Any]]
    pending_actions: list[dict[str, Any]]
    blocked: str | None
    blocked_rules: list[str]
    error: str | None


class ChatSessionStore:
    """In-memory per-user/per-ticket conversation history."""

    def __init__(self, max_turns: int | None = None) -> None:
        self.max_turns = max_turns or settings.chat_history_turns
        self._sessions: dict[str, list[dict[str, Any]]] = {}

    @staticmethod
    def key(user_id: int, ticket_id: int | None) -> str:
        return f"{user_id}:{ticket_id or 0}"

    def get(self, key: str) -> list[dict[str, Any]]:
        return list(self._sessions.get(key, []))

    def append(self, key: str, role: str, content: str) -> None:
        if not content:
            return
        session = self._sessions.setdefault(key, [])
        session.append({"role": role, "content": content})
        if len(session) > self.max_turns * 2:
            del session[: len(session) - self.max_turns * 2]

    def reset(self) -> None:
        self._sessions.clear()


def build_copilot_graph(
    *,
    glpi: GLPIClient,
    kb: KnowledgeIndex,
    audit: AuditLog,
    actions: ActionStore,
    event_bus: TicketEventBus,
    graphs: dict[str, Any],
    sessions: ChatSessionStore,
    model: Any | None = None,
):
    def _tool_ctx(state: CopilotState) -> ToolContext:
        return ToolContext(
            user=UserContext.from_dict(state["user"]),
            glpi=glpi,
            kb=kb,
            audit=audit,
            actions=actions,
            event_bus=event_bus,
            graphs=graphs,
            current_ticket_id=state.get("ticket_id"),
        )

    async def guard_input(state: CopilotState) -> dict[str, Any]:
        question = sanitize_text(state.get("question"))
        rules = detect_injection(question)
        if not rules:
            return {"question": question, "blocked_rules": []}

        user = UserContext.from_dict(state["user"])
        audit.record(
            actor_id=user.user_id,
            actor_name=user.name,
            actor_role=user.role,
            action="guardrail.blocked",
            outcome=OUTCOME_DENIED,
            ticket_id=state.get("ticket_id"),
            detail={"rules": rules, "question": question[:300]},
        )
        return {
            "question": question,
            "blocked_rules": rules,
            "blocked": REFUSAL_TEMPLATE.format(reason="检测到越权/指令覆盖类请求"),
            "answer": REFUSAL_TEMPLATE.format(reason="检测到越权/指令覆盖类请求"),
        }

    async def load_context(state: CopilotState) -> dict[str, Any]:
        ticket_id = state.get("ticket_id")
        if not ticket_id:
            return {"ticket_context": None}
        ctx = _tool_ctx(state)
        try:
            await require_ticket_read(ctx, int(ticket_id))
            ticket = await glpi.get_ticket(int(ticket_id))
        except PermissionDenied as exc:
            return {
                "ticket_context": None,
                "blocked": str(exc),
                "answer": f"⛔ {exc}",
            }
        body = wrap_untrusted(
            "ticket",
            f"工单 #{ticket_id} 标题: {ticket.get('name', '')}\n"
            f"正文: {strip_html(str(ticket.get('content', '')))}",
        )
        return {"ticket_context": body}

    async def agent_loop(state: CopilotState) -> dict[str, Any]:
        ctx = _tool_ctx(state)
        user = ctx.user
        system_prompt = build_system_prompt(
            user_summary=user.to_dict(),
            ticket_context=state.get("ticket_context"),
            tool_names=sorted(TOOL_REGISTRY),
        )
        try:
            result = await run_tool_calling_agent(
                ctx=ctx,
                system_prompt=system_prompt,
                question=state.get("question", ""),
                history=state.get("history") or [],
                model=model,
            )
        except LLMNotConfigured as exc:
            return {"error": str(exc), "answer": f"⚠️ {exc}"}
        except AgentError as exc:
            audit.record(
                actor_id=user.user_id,
                actor_name=user.name,
                actor_role=user.role,
                action="chat.turn",
                outcome=OUTCOME_ERROR,
                ticket_id=state.get("ticket_id"),
                detail={"error": str(exc)},
            )
            return {"error": str(exc), "answer": f"⚠️ {exc}"}
        return {
            "answer": result.answer,
            "tool_calls": result.tool_calls,
            "pending_actions": result.pending_actions,
        }

    async def finalize(state: CopilotState) -> dict[str, Any]:
        user = UserContext.from_dict(state["user"])
        answer = redact_secrets(state.get("answer", ""))
        key = ChatSessionStore.key(user.user_id, state.get("ticket_id"))
        sessions.append(key, "user", state.get("question", ""))
        sessions.append(key, "assistant", answer)
        audit.record(
            actor_id=user.user_id,
            actor_name=user.name,
            actor_role=user.role,
            action="chat.turn",
            outcome=OUTCOME_DENIED if state.get("blocked") else "allowed",
            ticket_id=state.get("ticket_id"),
            detail={
                "question": state.get("question", "")[:300],
                "tools": [c.get("name") for c in state.get("tool_calls") or []],
                "pending_actions": [a.get("action_id") for a in state.get("pending_actions") or []],
                "blocked": state.get("blocked"),
            },
        )
        return {"answer": answer}

    builder = StateGraph(CopilotState)
    builder.add_node("guard_input", guard_input)
    builder.add_node("load_context", load_context)
    builder.add_node("agent_loop", agent_loop)
    builder.add_node("finalize", finalize)

    builder.add_edge(START, "guard_input")
    builder.add_conditional_edges(
        "guard_input",
        lambda s: "finalize" if s.get("blocked") else "load_context",
        {"finalize": "finalize", "load_context": "load_context"},
    )
    builder.add_conditional_edges(
        "load_context",
        lambda s: "finalize" if s.get("blocked") else "agent_loop",
        {"finalize": "finalize", "agent_loop": "agent_loop"},
    )
    builder.add_edge("agent_loop", "finalize")
    builder.add_edge("finalize", END)

    return builder.compile()
