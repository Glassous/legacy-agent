from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from app.config import settings


def has_live_llm() -> bool:
    return bool(settings.llm_api_key.strip())


def get_chat_model(temperature: float = 0.1) -> ChatOpenAI:
    return ChatOpenAI(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        temperature=temperature,
        timeout=25.0,
    )


async def invoke_json_llm(system_prompt: str, user_prompt: str) -> dict[str, Any] | None:
    """Call live OpenAI-compatible LLM and parse JSON output; returns None if disabled/failed."""
    if not has_live_llm():
        return None
    try:
        llm = get_chat_model()
        resp = await llm.ainvoke([
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ])
        text = str(resp.content).strip()
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        return json.loads(text)
    except Exception:
        return None
