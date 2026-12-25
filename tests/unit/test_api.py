"""Smoke tests for the FastAPI dashboard backend."""

from __future__ import annotations

from fastapi.testclient import TestClient

from dashboard.api.main import app


def test_api_health_and_core_routes() -> None:
    client = TestClient(app)
    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_overview = client.get("/api/overview")
    assert r_overview.status_code == 200
    body = r_overview.json()
    assert "documents" in body
    assert "reference_data" in body
    assert "llm_cost" in body

    assert client.get("/api/policies").status_code == 200
    assert client.get("/api/services").status_code == 200
    assert client.get("/api/variations").status_code == 200
    assert client.get("/api/review-queue").status_code == 200
    assert client.get("/api/validation-runs").status_code == 200
