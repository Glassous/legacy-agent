from __future__ import annotations

import html
import re
from typing import Any
import httpx

from app.config import settings


_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    unescaped = html.unescape(text)
    cleaned = _TAG_RE.sub(" ", unescaped)
    return re.sub(r"\s+", " ", cleaned).strip()


class GLPIClient:
    """Async REST API client for GLPI 12 (/apirest.php)."""

    def __init__(
        self,
        base_url: str | None = None,
        app_token: str | None = None,
        user_token: str | None = None,
    ) -> None:
        self.base_url = (base_url or settings.glpi_api_url).rstrip("/")
        self.app_token = app_token or settings.glpi_app_token
        self.user_token = user_token or settings.glpi_user_token
        self._session_token: str | None = None

    def _base_headers(self) -> dict[str, str]:
        return {
            "App-Token": self.app_token,
            "Content-Type": "application/json",
        }

    async def init_session(self, client: httpx.AsyncClient) -> str:
        headers = {
            **self._base_headers(),
            "Authorization": f"user_token {self.user_token}",
        }
        resp = await client.get(f"{self.base_url}/initSession", headers=headers, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
        self._session_token = data["session_token"]
        return self._session_token

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        async with httpx.AsyncClient() as client:
            if not self._session_token:
                await self.init_session(client)

            headers = {
                **self._base_headers(),
                "Session-Token": self._session_token or "",
            }
            url = f"{self.base_url}{path}"
            resp = await client.request(
                method, url, headers=headers, params=params, json=json_body, timeout=15.0
            )
            if resp.status_code == 401:
                await self.init_session(client)
                headers["Session-Token"] = self._session_token or ""
                resp = await client.request(
                    method, url, headers=headers, params=params, json=json_body, timeout=15.0
                )
            resp.raise_for_status()
            if not resp.content:
                return {}
            return resp.json()

    async def get_ticket(self, ticket_id: int) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/Ticket/{ticket_id}",
            params={"expand_dropdowns": "true", "with_logs": "false"},
        )

    async def get_ticket_followups(self, ticket_id: int) -> list[dict[str, Any]]:
        data = await self._request(
            "GET", f"/Ticket/{ticket_id}/ITILFollowup", params={"range": "0-50"}
        )
        return data if isinstance(data, list) else []

    async def get_ticket_validations(self, ticket_id: int) -> list[dict[str, Any]]:
        data = await self._request(
            "GET", f"/Ticket/{ticket_id}/TicketValidation", params={"range": "0-20"}
        )
        return data if isinstance(data, list) else []

    async def get_ticket_solutions(self, ticket_id: int) -> list[dict[str, Any]]:
        data = await self._request(
            "GET", f"/Ticket/{ticket_id}/ITILSolution", params={"range": "0-20"}
        )
        return data if isinstance(data, list) else []

    async def get_ticket_items(self, ticket_id: int) -> list[dict[str, Any]]:
        data = await self._request(
            "GET", f"/Ticket/{ticket_id}/Item_Ticket", params={"range": "0-20"}
        )
        return data if isinstance(data, list) else []

    async def get_ticket_users(self, ticket_id: int) -> list[dict[str, Any]]:
        """Ticket_User rows (type: 1=requester, 2=assigned, 3=observer)."""
        data = await self._request(
            "GET", f"/Ticket/{ticket_id}/Ticket_User", params={"range": "0-50"}
        )
        return data if isinstance(data, list) else []

    async def get_ticket_groups(self, ticket_id: int) -> list[dict[str, Any]]:
        """Group_Ticket rows (type: 1=requester, 2=assigned)."""
        data = await self._request(
            "GET", f"/Ticket/{ticket_id}/Group_Ticket", params={"range": "0-50"}
        )
        return data if isinstance(data, list) else []

    async def list_ticket_users(self, limit: int = 500) -> list[dict[str, Any]]:
        data = await self._request("GET", "/Ticket_User", params={"range": f"0-{limit}"})
        return data if isinstance(data, list) else []

    async def list_ticket_groups(self, limit: int = 500) -> list[dict[str, Any]]:
        data = await self._request("GET", "/Group_Ticket", params={"range": f"0-{limit}"})
        return data if isinstance(data, list) else []

    async def update_ticket(self, ticket_id: int, fields: dict[str, Any]) -> Any:
        return await self._request(
            "PUT", f"/Ticket/{ticket_id}", json_body={"input": fields}
        )

    async def add_followup(
        self, ticket_id: int, content_html: str, *, is_private: bool = True
    ) -> Any:
        return await self._request(
            "POST",
            f"/Ticket/{ticket_id}/ITILFollowup",
            json_body={
                "input": {
                    "itemtype": "Ticket",
                    "items_id": ticket_id,
                    "is_private": 1 if is_private else 0,
                    "content": content_html,
                }
            },
        )

    async def link_item_to_ticket(
        self, ticket_id: int, itemtype: str, items_id: int
    ) -> Any:
        return await self._request(
            "POST",
            f"/Ticket/{ticket_id}/Item_Ticket",
            json_body={
                "input": {
                    "itemtype": itemtype,
                    "items_id": items_id,
                    "tickets_id": ticket_id,
                }
            },
        )

    async def update_validation(
        self, validation_id: int, status: int, comment: str
    ) -> Any:
        # GLPI CommonITILValidation: 3 = ACCEPTED, 4 = REFUSED
        return await self._request(
            "PUT",
            f"/TicketValidation/{validation_id}",
            json_body={
                "input": {
                    "id": validation_id,
                    "status": status,
                    "comment_validation": comment,
                }
            },
        )

    async def list_items(self, itemtype: str, limit: int = 100) -> list[dict[str, Any]]:
        data = await self._request(
            "GET", f"/{itemtype}", params={"range": f"0-{limit}", "expand_dropdowns": "true"}
        )
        return data if isinstance(data, list) else []

    async def create_kb_item(
        self, name: str, answer_html: str, *, is_faq: bool = True
    ) -> Any:
        return await self._request(
            "POST",
            "/KnowbaseItem",
            json_body={
                "input": {
                    "name": name,
                    "answer": answer_html,
                    "is_faq": 1 if is_faq else 0,
                    "entities_id": 0,
                    "is_recursive": 1,
                }
            },
        )
