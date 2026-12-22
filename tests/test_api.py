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


@pytest.mark.parametrize("field", ["service_token", "hash_salt"])
def test_short_secrets_refuse_to_start(settings, driver, field):
    with pytest.raises(SystemExit):
        create_app(dataclasses.replace(settings, **{field: "kisa"}), driver)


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


PHASE_1_ORDER = ["team.upserted", "player.upserted", "match.upserted", "match_event.upserted",
                 "fan.upserted", "fan_event.upserted", "consent.changed", "fan_event.deleted", "fan.deleted"]


def test_phase_1_batch_applies_in_order(client, auth):
    events = [envelope(t, copy.deepcopy(PAYLOADS[t]), version=2 if t == "consent.changed" else 1)
              for t in PHASE_1_ORDER]
    res = client.post("/v1/events", json={"events": events}, headers=auth)
    assert res.status_code == 200, res.json()
    assert res.json() == {"applied": len(events), "skipped": 0}
    again = client.post("/v1/events", json={"events": events[:4]}, headers=auth)
    assert again.json() == {"applied": 0, "skipped": 4}


def test_batch_stops_at_first_failure_and_keeps_earlier(client, auth):
    events = [envelope("team.upserted", copy.deepcopy(PAYLOADS["team.upserted"])),
              envelope("fan_event.upserted", copy.deepcopy(PAYLOADS["fan_event.upserted"])),  # taraftar yok
              envelope("player.upserted", copy.deepcopy(PAYLOADS["player.upserted"]))]
    res = client.post("/v1/events", json={"events": events}, headers=auth)
    assert res.status_code == 422
    assert res.json() | {"detail": None} == {"error": "fan_not_found", "detail": None, "failedAt": 1,
                                             "applied": 1, "skipped": 0}


def test_later_phase_event_type_is_refused(client, auth):
    event = envelope("fan_fact.upserted", copy.deepcopy(PAYLOADS["fan_fact.upserted"]))
    res = client.post("/v1/events", json={"events": [event]}, headers=auth)
    assert res.status_code == 422 and res.json()["error"] == "unsupported_event"


def test_delete_fan_endpoint(client, auth):
    client.post("/v1/events", json={"events": [envelope("fan.upserted", copy.deepcopy(PAYLOADS["fan.upserted"]))]},
                headers=auth)
    assert client.delete(f"/v1/fans/{USER}").status_code == 401
    assert client.delete(f"/v1/fans/{USER}", headers=auth).json() == {"removed": 1}
    assert client.delete(f"/v1/fans/{USER}", headers=auth).json() == {"removed": 0}
    assert client.delete("/v1/fans/not-a-uuid", headers=auth).status_code == 422


@pytest.mark.parametrize("method, path", [
    ("post", f"/v1/fans/{USER}/forget"),
    ("get", f"/v1/fans/{USER}/export"),
])
def test_later_phase_endpoints(client, auth, method, path):
    assert getattr(client, method)(path).status_code == 401
    assert getattr(client, method)(path, headers=auth).status_code == 501


def test_knowledge_search_route(client, auth, settings):
    body = {"teamRef": "test-team", "queryEmbedding": emb()}
    assert client.post("/v1/knowledge/search", json=body).status_code == 401
    res = client.post("/v1/knowledge/search", json=body, headers=auth)
    assert res.status_code == 200 and res.json() == {"items": []}
    res = client.post("/v1/knowledge/search", json=body | {"queryEmbedding": emb(model="other")}, headers=auth)
    assert res.status_code == 422 and res.json()["error"] == "embedding_mismatch"


def test_recall_route(client, auth, settings):
    body = {"userId": USER, "teamRef": "test-team", "queryEmbedding": emb()}
    assert client.post("/v1/recall", json=body).status_code == 401
    res = client.post("/v1/recall", json=body, headers=auth)
    assert res.status_code == 200 and res.json() == {"items": []}  # böyle bir taraftar yok
    res = client.post("/v1/recall", json=body | {"queryEmbedding": emb(model="other")}, headers=auth)
    assert res.status_code == 422 and res.json()["error"] == "embedding_mismatch"
    res = client.post("/v1/recall", content=b"not json", headers=auth | {"content-type": "application/json"})
    assert res.status_code == 422
