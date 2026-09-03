"""API coverage for the self-hosted categories, analytics, exports, and webhooks."""

import hashlib
import hmac
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi", reason="fastapi not installed")

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import memory_store  # noqa: E402
from auth import require_admin, verify_auth  # noqa: E402
from db import Base, get_db  # noqa: E402
from models import RequestLog  # noqa: E402
from routers import analytics, categories, exports, webhooks  # noqa: E402
from webhook_dispatch import signature_for  # noqa: E402


class FakeVectorStore:
    def __init__(self):
        self.rows = {
            "memory-1": SimpleNamespace(
                id="memory-1",
                payload={
                    "data": "Uses Python for backend services",
                    "user_id": "alice",
                    "categories": ["engineering"],
                    "created_at": "2026-08-16T10:00:00+00:00",
                },
            ),
            "memory-2": SimpleNamespace(
                id="memory-2",
                payload={
                    "data": "Prefers dark mode",
                    "user_id": "bob",
                    "created_at": "2026-08-17T10:00:00+00:00",
                },
            ),
        }

    def list(self, top_k=100, filters=None):
        return [list(self.rows.values())[:top_k]]

    def get(self, vector_id):
        return self.rows.get(vector_id)

    def update(self, vector_id, vector=None, payload=None):
        if payload is not None:
            self.rows[vector_id].payload = payload


@pytest.fixture
def data_tools_client(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    test_session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)

    fake_memory = SimpleNamespace(vector_store=FakeVectorStore())
    monkeypatch.setattr(memory_store, "get_memory_instance", lambda: fake_memory)
    monkeypatch.setattr(categories, "get_memory_instance", lambda: fake_memory)

    def override_db():
        session = test_session()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(categories.router)
    app.include_router(analytics.router)
    app.include_router(exports.router)
    app.include_router(webhooks.router)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[verify_auth] = lambda: SimpleNamespace(role="admin")
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(role="admin")

    return TestClient(app), test_session, fake_memory


def test_category_crud_and_assignment(data_tools_client):
    client, _, fake_memory = data_tools_client
    created = client.post(
        "/categories",
        json={
            "name": "Engineering",
            "description": "Technical implementation details",
            "color": "#2563EB",
            "auto_assign": True,
        },
    )
    assert created.status_code == 201
    assert created.json()["slug"] == "engineering"

    listed = client.get("/categories")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["memory_count"] == 1
    assert listed.json()["assigned_memories"] == 1

    assigned = client.post(
        "/categories/assign",
        json={"memory_ids": ["memory-2"], "categories": ["engineering"], "mode": "replace"},
    )
    assert assigned.status_code == 200
    assert assigned.json()["updated"] == 1
    assert fake_memory.vector_store.rows["memory-2"].payload["categories"] == ["engineering"]


def test_export_preview_and_csv_download(data_tools_client):
    client, _, _ = data_tools_client
    preview = client.get("/exports/preview", params={"user_id": "alice"})
    assert preview.status_code == 200
    assert preview.json()["total"] == 1
    assert preview.json()["sample"][0]["categories"] == ["engineering"]

    exported = client.get("/exports/download", params={"format": "csv", "category": "engineering"})
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert "Uses Python for backend services" in exported.text


def test_analytics_aggregates_request_logs(data_tools_client):
    client, test_session, _ = data_tools_client
    now = datetime.now(timezone.utc)
    with test_session() as session:
        session.add_all(
            [
                RequestLog(
                    method="POST",
                    path="/memories",
                    status_code=200,
                    latency_ms=100,
                    auth_type="api_key",
                    created_at=now - timedelta(hours=2),
                ),
                RequestLog(
                    method="POST",
                    path="/memories",
                    status_code=500,
                    latency_ms=300,
                    auth_type="api_key",
                    created_at=now - timedelta(hours=1),
                ),
            ]
        )
        session.commit()

    response = client.get("/analytics", params={"range": "24h"})
    assert response.status_code == 200
    body = response.json()
    assert body["total_requests"] == 2
    assert body["success_rate"] == 50.0
    assert body["avg_latency_ms"] == 200.0
    assert body["operations"][0]["count"] == 2


def test_webhook_crud_hides_secret_after_creation(data_tools_client):
    client, _, _ = data_tools_client
    created = client.post(
        "/webhooks",
        json={
            "name": "Audit sink",
            "url": "https://example.com/mem0",
            "events": ["memory.created", "memory.deleted"],
            "active": True,
        },
    )
    assert created.status_code == 201
    assert created.json()["signing_secret"].startswith("whsec_")

    listed = client.get("/webhooks")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["name"] == "Audit sink"
    assert "signing_secret" not in listed.json()["items"][0]

    webhook_id = created.json()["id"]
    updated = client.put(f"/webhooks/{webhook_id}", json={"active": False})
    assert updated.status_code == 200
    assert updated.json()["active"] is False


def test_webhook_signature_is_hmac_sha256():
    body = b'{"hello":"world"}'
    expected = hmac.new(b"secret", b"123." + body, hashlib.sha256).hexdigest()
    assert signature_for("secret", 123, body) == f"t=123,v1={expected}"


def test_category_response_parser_rejects_unknown_slugs():
    result = categories._parse_category_response(
        '{"categories": ["engineering", "not-configured"]}',
        {"engineering"},
    )
    assert result == ["engineering"]
