"""Endpoint-level authorization tests for the FastAPI surface."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app import audit as audit_module
from app import main as main_module
from app.config import settings
from tests.test_security import EMPLOYEE, SUPERVISOR, TECHNICIAN, FakeGLPI, signed_headers


@pytest.fixture
def client(monkeypatch) -> Iterator[TestClient]:
    base = Path(__file__).parent / "_tmp"
    base.mkdir(exist_ok=True)
    monkeypatch.setattr(settings, "checkpoint_db_path", str(base / "checkpoints.db"))
    monkeypatch.setattr(audit_module.audit_log, "path", str(base / "audit.jsonl"))
    monkeypatch.setattr(main_module.runtime, "glpi", FakeGLPI())
    with TestClient(main_module.app) as test_client:
        yield test_client


def post_json(client: TestClient, path: str, payload: dict[str, Any], identity: dict[str, Any]):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = signed_headers(identity, "POST", path, body)
    headers["Content-Type"] = "application/json"
    return client.post(path, content=body, headers=headers)


def get(client: TestClient, path: str, identity: dict[str, Any]):
    return client.get(path, headers=signed_headers(identity, "GET", path, b""))


def test_health_reports_llm_state(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["llm_configured"] is False


def test_chat_requires_signed_identity(client: TestClient):
    resp = client.post("/chat", json={"message": "你好"})
    assert resp.status_code == 401


def test_chat_rejects_tampered_signature(client: TestClient):
    body = json.dumps({"message": "你好"}, ensure_ascii=False).encode("utf-8")
    headers = signed_headers(EMPLOYEE, "POST", "/chat", body)
    headers["x-ai-signature"] = "deadbeef"
    headers["Content-Type"] = "application/json"
    resp = client.post("/chat", content=body, headers=headers)
    assert resp.status_code == 401


def test_chat_accepts_signed_identity(client: TestClient):
    resp = post_json(client, "/chat", {"message": "我的工单怎么了", "ticket_id": 5}, EMPLOYEE)
    assert resp.status_code == 200
    data = resp.json()
    # No LLM key in tests: the agent must fail closed with a clear message.
    assert data["error"]
    assert data["identity"]["role"] == "self_service"


def test_employee_cannot_read_audit(client: TestClient):
    assert get(client, "/audit", EMPLOYEE).status_code == 403
    assert get(client, "/audit", SUPERVISOR).status_code == 200


def test_employee_cannot_read_foreign_ticket_state(client: TestClient):
    assert get(client, "/agents/state/9", EMPLOYEE).status_code == 403
    assert get(client, "/agents/state/5", EMPLOYEE).status_code == 200


def test_technician_cannot_trigger_triage(client: TestClient):
    resp = post_json(client, "/agents/triage/5", {}, TECHNICIAN)
    assert resp.status_code == 403


def test_employee_cannot_run_ops_agents(client: TestClient):
    resp = post_json(client, "/agents/ops/report", {}, EMPLOYEE)
    assert resp.status_code == 403


def test_internal_reset_requires_token_or_admin(client: TestClient):
    assert client.post("/internal/reset").status_code == 401
    ok = client.post("/internal/reset", headers={"X-Internal-Token": settings.internal_reset_token})
    assert ok.status_code == 200
    assert ok.json()["reset"] is True


def test_resume_requires_pending_hitl(client: TestClient):
    body = json.dumps({"graph": "triage", "payload": {"approved": True}}).encode("utf-8")
    headers = signed_headers(SUPERVISOR, "POST", "/agents/resume/triage-5", body)
    headers["Content-Type"] = "application/json"
    resp = client.post("/agents/resume/triage-5", content=body, headers=headers)
    assert resp.status_code == 404


def test_preflight_requires_identity(client: TestClient):
    assert client.post("/agents/preflight", json={"title": "x"}).status_code == 401
    resp = post_json(client, "/agents/preflight", {"title": "VPN 809", "content": ""}, EMPLOYEE)
    assert resp.status_code == 200
    assert "should_deflect" in resp.json()
