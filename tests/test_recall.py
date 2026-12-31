"""Faz 3: vektörün grafa girişi ve `recall()` sıralaması, sert filtreler."""

from __future__ import annotations

import math

import pytest

from brain import recall, sync

from samples import DIM, MODEL
from test_sync import PLAYER, World, clean, enrichment, one, uid


def axis(*weights: float) -> list[float]:
    """İlk eksenlerde verilen ağırlıklar, gerisi 0; birim uzunlukta."""
    vector = list(weights) + [0.0] * (DIM - len(weights))
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector]


def embedded(world: World, event_id: str, vector: list[float], version: int = 10, **over) -> str:
    payload = enrichment(world, event_id, entities=[], **over) | {"embedding": {"model": MODEL, "vector": vector}}
    return world.apply("fan_event.enriched", payload, version)


def ask(world: World, driver, settings, vector: list[float], **over) -> list[dict]:
    body = {"userId": world.user, "teamRef": "test-team", "queryEmbedding": {"model": MODEL, "vector": vector},
            "k": 5, **over}
    query = recall.parse_query(body, settings)
    with driver.session(database=settings.neo4j_database) as session:
        return session.execute_read(recall.recall, query, settings)


@pytest.fixture
def world(driver, settings):
    w = World(driver, settings)
    w.match_world()
    w.fan()
    return w


def test_vector_makes_the_event_recallable_and_a_new_reading_drops_it(world, session, settings):
    event_id, _ = world.event()
    embedded(world, event_id, axis(1))
    row = one(session, "MATCH (e:FanEvent {id: $e}) RETURN e:Recallable AS r, size(e.embedding) AS n, "
                       "e.embeddingModel AS m", e=event_id)
    assert (row["r"], row["n"], row["m"]) == (True, DIM, MODEL)
    # Metin değişti, vektörü henüz yok: eski vektör yanlış aday olmasın.
    world.apply("fan_event.enriched", enrichment(world, event_id, text="Başka söz"), version=11)
    row = one(session, "MATCH (e:FanEvent {id: $e}) RETURN e:Recallable AS r, e.embedding AS v", e=event_id)
    assert (row["r"], row["v"]) == (False, None)
    clean(session, settings)


def test_sensitive_event_gets_no_vector(world, session, settings):
    event_id, _ = world.event()
    embedded(world, event_id, axis(1), sensitive=True)
    assert one(session, "MATCH (e:FanEvent {id: $e}) RETURN e:Recallable AS r", e=event_id)["r"] is False
    clean(session, settings)


def test_recall_ranks_by_meaning_and_brings_the_match_forward(world, driver, settings, session):
    near, _ = world.event()
    far, _ = world.event()
    embedded(world, near, axis(1, 0.1), text="Derbide ağladım")
    embedded(world, far, axis(0.1, 1), text="Bilet aldım")
    items = ask(world, driver, settings, axis(1))
    assert [i["ownerId"] for i in items] == [near, far]
    assert items[0]["text"] == "Derbide ağladım" and items[0]["signals"]["cosine"] > items[1]["signals"]["cosine"]

    # Aynı maç ve oyuncu sinyali; ikisi de aynı maçta, oyuncu yalnız birinde.
    world.apply("fan_event.enriched", enrichment(world, far, text="Bilet aldım")
                | {"entities": [{"type": "player", "id": PLAYER}],
                   "embedding": {"model": MODEL, "vector": axis(0.1, 1)}}, 12)
    items = ask(world, driver, settings, axis(1), matchId=world.match)
    assert {i["signals"]["entity"] for i in items} == {1.0}
    other = uid()
    items = ask(world, driver, settings, axis(1), matchId=other, playerRefs=[PLAYER])
    assert {i["ownerId"]: i["signals"]["entity"] for i in items} == {near: 0.0, far: 0.5}
    clean(session, settings)


def test_recall_never_crosses_fans_clubs_or_consent(world, driver, settings, session):
    mine, _ = world.event()
    embedded(world, mine, axis(1))
    stranger = World(driver, settings)
    stranger.fan()
    theirs, _ = stranger.event(matchId=None, matchEventId=None, minute=None)
    embedded(stranger, theirs, axis(1))

    assert [i["ownerId"] for i in ask(world, driver, settings, axis(1))] == [mine]
    assert ask(world, driver, settings, axis(1), teamRef="test-rival") == []
    world.apply("consent.changed", {"userId": world.user, "memoryAi": False, "chatMemory": False}, version=2)
    assert ask(world, driver, settings, axis(1)) == []
    clean(session, settings)


def test_recall_refuses_another_model_and_skips_other_kinds(world, settings):
    base = {"userId": world.user, "teamRef": "test-team"}
    with pytest.raises(recall.RecallError) as info:
        recall.parse_query(base | {"queryEmbedding": {"model": "other", "vector": axis(1)}}, settings)
    assert info.value.code == "embedding_mismatch"
    with pytest.raises(recall.RecallError) as info:
        recall.parse_query(base, settings)
    assert info.value.code == "invalid_request"
    assert recall.parse_query(base | {"kinds": ["fact"]}, settings) is None
    assert sync.APPLIED  # modül yüklendi


def days_ago(days: float) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat().replace("+00:00", "Z")


def at_cosine(c: float, side: int) -> list[float]:
    """Sorgu `axis(1)` iken cosine'i tam `c` olan vektör; `side` farklı ilgisiz eksen."""
    weights = [0.0] * (side + 1)
    weights[0], weights[side] = c, math.sqrt(1 - c * c)
    return axis(*weights)


def test_a_new_but_unrelated_memory_does_not_bury_the_right_old_one(world, driver, settings, session):
    # Gerçek embedding'lerdeki gibi: ilgili ile ilgisizin cosine farkı küçük (0,77'ye 0,72).
    exam, _ = world.event(createdAt="2015-05-10T18:00:00Z")
    weather, _ = world.event(createdAt=days_ago(7))
    snack, _ = world.event(createdAt=days_ago(30))
    embedded(world, exam, at_cosine(0.772, 1), text="Ertesi gün sınavım vardı, maç yüzünden çalışamadım")
    embedded(world, weather, at_cosine(0.72, 2), text="Bugün hava buz gibi")
    embedded(world, snack, at_cosine(0.60, 3), text="Çekirdek, çay, koltuk")
    items = ask(world, driver, settings, axis(1))
    assert items[0]["ownerId"] == exam
    assert items[0]["signals"]["relevance"] == 1.0
    clean(session, settings)


def test_among_equally_relevant_memories_the_newer_comes_first(world, driver, settings, session):
    old, _ = world.event(createdAt="2019-03-01T18:00:00Z")
    new, _ = world.event(createdAt=days_ago(3))
    other, _ = world.event(createdAt=days_ago(1))
    embedded(world, old, at_cosine(0.80, 1), text="Derbide ağladım")
    embedded(world, new, at_cosine(0.80, 2), text="Derbide yine ağladım")
    embedded(world, other, at_cosine(0.50, 3), text="Bilet aldım")
    assert [i["ownerId"] for i in ask(world, driver, settings, axis(1))] == [new, old, other]
    clean(session, settings)
