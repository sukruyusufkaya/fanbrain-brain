"""API: sağlık, jeton, olay doğrulaması ve henüz açılmamış uçlar."""

from __future__ import annotations

import copy
import dataclasses

import pytest
from fastapi.testclient import TestClient

from brain.api.app import create_app

from samples import PAYLOADS, USER, emb, envelope


@pytest.fixture
def client(settings, driver):
    with TestClient(create_app(settings, driver)) as c:
        yield c


@pytest.fixture
def auth(settings):
    return {"x-service-token": settings.service_token}


def test_short_token_refuses_to_start(settings, driver):
    with pytest.raises(SystemExit):
        create_app(dataclasses.replace(settings, service_token="kisa"), driver)


def test_health(client, settings):
    body = client.get("/v1/health").json()
    assert body["status"] == "ok"
    assert body["neo4j"]["edition"]
    assert body["schemaVersion"] >= 3
    assert body["embedding"] == {"model": settings.embedding_model, "dim": settings.embedding_dim}
    assert "violations" not in body


def test_deep_health_needs_token(client, auth):
    assert client.get("/v1/health?deep=true").status_code == 401
    body = client.get("/v1/health?deep=true", headers=auth).json()
    assert body["violations"] == {}


def test_events_need_token(client):
    events = [envelope("fan.deleted", copy.deepcopy(PAYLOADS["fan.deleted"]))]
    assert client.post("/v1/events", json={"events": events}).status_code == 401
    assert client.post("/v1/events", json={"events": events},
                       headers={"x-service-token": "x" * 40}).status_code == 401


def test_invalid_event_reports_its_position(client, auth):
    good = envelope("fan.deleted", copy.deepcopy(PAYLOADS["fan.deleted"]))
    bad = envelope("fan.upserted", {**PAYLOADS["fan.upserted"], "phone": "+90555"})
    res = client.post("/v1/events", json={"events": [good, bad]}, headers=auth)
    assert res.status_code == 422
    assert res.json()["error"] == "invalid_event" and res.json()["failedAt"] == 1


def test_embedding_mismatch_is_named(client, auth):
    payload = copy.deepcopy(PAYLOADS["fan_fact.upserted"])
    payload["embedding"] = emb(dim=256)
    res = client.post("/v1/events", json={"events": [envelope("fan_fact.upserted", payload)]}, headers=auth)
    assert res.status_code == 422 and res.json()["error"] == "embedding_mismatch"


@pytest.mark.parametrize("body", [{}, {"events": []}, {"events": "x"}, []])
def test_malformed_body(client, auth, body):
    assert client.post("/v1/events", json=body, headers=auth).status_code == 422


def test_valid_events_wait_for_phase_1(client, auth):
    events = [envelope(t, copy.deepcopy(p)) for t, p in PAYLOADS.items()]
    res = client.post("/v1/events", json={"events": events}, headers=auth)
    assert res.status_code == 501 and res.json()["error"] == "not_implemented"


@pytest.mark.parametrize("method, path", [
    ("post", "/v1/recall"), ("post", "/v1/knowledge/search"), ("post", f"/v1/fans/{USER}/forget"),
    ("delete", f"/v1/fans/{USER}"), ("get", f"/v1/fans/{USER}/export"),
])
def test_later_phase_endpoints(client, auth, method, path):
    assert getattr(client, method)(path).status_code == 401
    assert getattr(client, method)(path, headers=auth).status_code == 501
