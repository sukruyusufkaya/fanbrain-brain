"""Sözleşme örnekleri: her olay türü için geçerli bir olay."""

from __future__ import annotations

import uuid

DIM = 1024
MODEL = "text-embedding-3-small"
USER = "11111111-1111-4111-8111-111111111111"
MATCH = "22222222-2222-4222-8222-222222222222"
EVENT = "33333333-3333-4333-8333-333333333333"
TS = "2026-12-21T19:45:00Z"


def emb(dim: int = DIM, model: str = MODEL) -> dict:
    return {"model": model, "vector": [0.01] * dim}


def envelope(type_: str, payload: dict, version: int = 1) -> dict:
    return {"eventId": str(uuid.uuid4()), "type": type_, "occurredAt": TS, "version": version, "payload": payload}


PAYLOADS: dict[str, dict] = {
    "fan.upserted": {"userId": USER, "teamRef": "test-team", "locale": "tr", "memoryAi": True, "chatMemory": False},
    "fan.deleted": {"userId": USER},
    "consent.changed": {"userId": USER, "memoryAi": False, "chatMemory": False},
    "team.upserted": {"teamRef": "test-team", "shortName": "FB", "countryCode": "TR"},
    "player.upserted": {"playerRef": "test-p-10", "name": "Örnek Oyuncu", "teamRef": "test-team"},
    "match.upserted": {"matchId": MATCH, "kickoffAt": TS, "status": "LIVE", "homeTeamRef": "test-team",
                       "awayTeamRef": "test-rival", "teamRefs": ["test-team"], "homeScore": 1, "awayScore": 0,
                       "finishedAt": None},
    "match_event.upserted": {"id": str(uuid.uuid4()), "matchId": MATCH, "minute": 67, "kind": "goal",
                             "side": "home", "teamRef": "test-team", "playerRef": "test-p-10", "assistRef": None},
    "fan_event.upserted": {"id": EVENT, "userId": USER, "teamRef": "test-team", "kind": "roar",
                           "refTable": "roars", "refId": str(uuid.uuid4()), "matchId": MATCH, "minute": 67,
                           "visibility": "private", "createdAt": TS, "attrs": {"scoreHome": 1, "scoreAway": 0}},
    "fan_event.enriched": {"eventId": EVENT, "userId": USER, "text": "Golü gördün mü!", "lang": "tr",
                           "emotion": {"label": "joy", "intensity": 0.9},
                           "entities": [{"type": "player", "id": "test-p-10"}], "caption": None, "safety": "ok",
                           "model": "small", "version": "perception-v1", "embedding": emb()},
    "fan_event.deleted": {"id": EVENT, "userId": USER},
    "fan_fact.upserted": {"id": str(uuid.uuid4()), "userId": USER, "teamRef": "test-team",
                          "text": "Maçları hep babamla izlerim", "kind": "ritual", "source": "said",
                          "entities": [], "lastUsedAt": None, "expiresAt": None, "embedding": emb()},
    "fan_fact.deleted": {"id": str(uuid.uuid4()), "userId": USER},
    "match_memory.upserted": {"userId": USER, "matchId": MATCH, "teamRef": "test-team", "summary": "Derbi gecesi",
                              "emotionCurve": [{"minute": 67, "label": "joy", "intensity": 0.9}],
                              "highlights": [EVENT], "watchedAt": "STADIUM", "predictionHit": True,
                              "builtAt": TS, "embedding": emb()},
    "match_memory.deleted": {"id": f"{USER}:{MATCH}", "userId": USER},
    "fan_profile.upserted": {"userId": USER, "teamRef": "test-team", "traits": {"watch_habit": "STADIUM"},
                             "evidence": {"watch_habit": {"count": 4}},
                             "favourites": [{"playerRef": "test-p-10", "score": 0.8, "evidence": 5, "lastAt": TS}],
                             "rebuiltAt": TS},
    "kb_document.upserted": {"id": str(uuid.uuid4()), "teamRef": "test-team", "locale": "tr", "kind": "legend",
                             "title": "Efsane", "sourceUrl": None, "approvedBy": "operator-1", "validFrom": TS,
                             "entities": [], "chunks": [{"id": str(uuid.uuid4()), "ord": 0, "text": "Bir efsane.",
                                                         "embedding": emb()}]},
    "kb_document.deleted": {"id": str(uuid.uuid4())},
}
