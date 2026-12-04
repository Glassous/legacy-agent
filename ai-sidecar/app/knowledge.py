from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from app.glpi_client import GLPIClient, strip_html


_TOKEN_RE = re.compile(r"[a-zA-Z0-9_\-\.]+|[\u4e00-\u9fff]")


def _tokenize(text: str) -> list[str]:
    tokens = [t.lower() for t in _TOKEN_RE.findall(text)]
    # Add 2-char Chinese bigrams for better phrase matching without external embeddings
    cjk = [t for t in tokens if "\u4e00" <= t <= "\u9fff"]
    bigrams = [cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1)]
    return tokens + bigrams


def _cosine_score(query: str, doc: str) -> float:
    q_cnt = Counter(_tokenize(query))
    d_cnt = Counter(_tokenize(doc))
    if not q_cnt or not d_cnt:
        return 0.0
    common = set(q_cnt) & set(d_cnt)
    dot = sum(q_cnt[k] * d_cnt[k] for k in common)
    q_norm = math.sqrt(sum(v * v for v in q_cnt.values()))
    d_norm = math.sqrt(sum(v * v for v in d_cnt.values()))
    if q_norm == 0 or d_norm == 0:
        return 0.0
    return dot / (q_norm * d_norm)


class KnowledgeIndex:
    """In-memory hybrid index synchronized from GLPI KB, CMDB, and Ticket history."""

    def __init__(self) -> None:
        self.kb_items: list[dict[str, Any]] = []
        self.groups: list[dict[str, Any]] = []
        self.categories: list[dict[str, Any]] = []
        self.computers: list[dict[str, Any]] = []
        self.network_equipments: list[dict[str, Any]] = []
        self.solved_tickets: list[dict[str, Any]] = []
        self._loaded = False

    async def sync(self, glpi: GLPIClient, *, force: bool = False) -> None:
        if self._loaded and not force:
            return
        self.kb_items = await glpi.list_items("KnowbaseItem", limit=100)
        self.groups = await glpi.list_items("Group", limit=50)
        self.categories = await glpi.list_items("ITILCategory", limit=50)
        self.computers = await glpi.list_items("Computer", limit=100)
        self.network_equipments = await glpi.list_items("NetworkEquipment", limit=100)
        tickets = await glpi.list_items("Ticket", limit=100)
        # GLPI status 5=SOLVED, 6=CLOSED
        self.solved_tickets = [t for t in tickets if int(t.get("status", 0)) in (5, 6)]
        self._loaded = True

    def reset(self) -> None:
        self._loaded = False
        self.kb_items.clear()
        self.groups.clear()
        self.categories.clear()
        self.computers.clear()
        self.network_equipments.clear()
        self.solved_tickets.clear()

    def search_kb(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        scored = []
        for item in self.kb_items:
            name = str(item.get("name", ""))
            ans = strip_html(str(item.get("answer", "")))
            score = _cosine_score(query, f"{name} {ans}")
            if score > 0.03:
                scored.append({
                    "id": item.get("id"),
                    "name": name,
                    "snippet": ans[:260],
                    "score": round(score, 3),
                })
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    def search_cmdb(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        scored = []
        for itemtype, rows in (
            ("Computer", self.computers),
            ("NetworkEquipment", self.network_equipments),
        ):
            for row in rows:
                name = str(row.get("name", ""))
                serial = str(row.get("serial", ""))
                comment = strip_html(str(row.get("comment", "")))
                score = _cosine_score(query, f"{name} {serial} {comment}")
                if serial and serial.lower() in query.lower():
                    score = max(score, 0.95)
                if score > 0.04:
                    scored.append({
                        "itemtype": itemtype,
                        "id": row.get("id"),
                        "name": name,
                        "serial": serial,
                        "comment": comment,
                        "score": round(score, 3),
                    })
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    def search_similar_tickets(
        self, query: str, exclude_id: int | None = None, top_k: int = 2
    ) -> list[dict[str, Any]]:
        scored = []
        for t in self.solved_tickets:
            tid = int(t.get("id", 0))
            if exclude_id and tid == exclude_id:
                continue
            name = str(t.get("name", ""))
            content = strip_html(str(t.get("content", "")))
            score = _cosine_score(query, f"{name} {content}")
            if score > 0.06:
                scored.append({
                    "id": tid,
                    "name": name,
                    "status": t.get("status"),
                    "score": round(score, 3),
                })
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    def find_group_id(self, name_hint: str) -> int | None:
        for g in self.groups:
            if name_hint in str(g.get("name", "")):
                return int(g["id"])
        return None

    def find_category_id(self, name_hint: str) -> int | None:
        for c in self.categories:
            if name_hint in str(c.get("name", "")):
                return int(c["id"])
        return None


knowledge_index = KnowledgeIndex()
