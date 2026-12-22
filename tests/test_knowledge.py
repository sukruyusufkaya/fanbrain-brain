"""Faz 5: kulüp bilgisinin grafa girişi ve `search()` sıralaması, sert filtreler."""

from __future__ import annotations

import pytest

from brain import knowledge, sync

from samples import MODEL, TS
from test_recall import axis
from test_sync import World, one, uid

TEAM, OTHER, APP = "test-team", "test-rival", "test-app"


@pytest.fixture
def world(driver, settings, monkeypatch):
    monkeypatch.setattr(knowledge, "APP_TEAM", APP)
    return World(driver, settings)


def doc(team: str = TEAM, *, chunks: list[tuple[str, list[float] | None]], doc_id: str | None = None,
        locale: str = "tr", **over) -> dict:
    return {"id": doc_id or uid(), "teamRef": team, "locale": locale, "kind": "legend", "title": "Efsane",
            "sourceUrl": None, "approvedBy": "console", "validFrom": TS, "entities": [],
            "chunks": [{"id": uid(), "ord": i, "text": text,
                        **({"embedding": {"model": MODEL, "vector": vec}} if vec else {})}
                       for i, (text, vec) in enumerate(chunks)], **over}


def ask(driver, settings, vector: list[float], team: str = TEAM, **over) -> list[dict]:
    body = {"teamRef": team, "queryEmbedding": {"model": MODEL, "vector": vector}, "k": 5, **over}
    query = knowledge.parse_query(body, settings)
    with driver.session(database=settings.neo4j_database) as session:
        return session.execute_read(knowledge.search, query, settings)


def test_document_and_chunks_enter_and_are_rewritten(world, session):
    payload = doc(chunks=[("Bir efsane.", axis(1)), ("Vektörsüz parça.", None)])
    assert world.apply("kb_document.upserted", payload, 1) == sync.APPLIED
    assert one(session, "MATCH (:KbDocument {id: $id})-[:HAS_CHUNK]->(c:KbChunk) RETURN count(c) AS c",
               id=payload["id"])["c"] == 2
    assert one(session, "MATCH (c:KbChunk:Recallable {documentId: $id}) RETURN count(c) AS c", id=payload["id"])["c"] == 1

    # Yeni sürüm: parça listesi bütünüyle yerini alır, eskisi kalmaz; eski sürüm yok sayılır.
    newer = payload | {"chunks": [{"id": uid(), "ord": 0, "text": "Tek parça.",
                                   "embedding": {"model": MODEL, "vector": axis(0, 1)}}]}
    assert world.apply("kb_document.upserted", newer, 2) == sync.APPLIED
    assert world.apply("kb_document.upserted", payload, 1) == sync.SKIPPED
    texts = session.run("MATCH (c:KbChunk {documentId: $id}) RETURN c.text AS t", id=payload["id"]).value()
    assert texts == ["Tek parça."]


def test_deleted_document_is_gone_and_never_comes_back(world, session):
    payload = doc(chunks=[("Bir efsane.", axis(1))])
    world.apply("kb_document.upserted", payload, 1)
    assert world.apply("kb_document.deleted", {"id": payload["id"]}, 2) == sync.APPLIED
    assert one(session, "MATCH (n) WHERE n.id = $id OR n.documentId = $id RETURN count(n) AS c", id=payload["id"])["c"] == 0
    assert world.apply("kb_document.upserted", payload, 3) == sync.SKIPPED


def test_search_ranks_by_meaning_within_the_club_and_the_app(world, driver, settings):
    world.apply("kb_document.upserted", doc(chunks=[("Kulübün efsanesi.", axis(1)), ("Başka konu.", axis(0, 1))]))
    world.apply("kb_document.upserted", doc(APP, chunks=[("Puanlar nasıl hesaplanır.", axis(0.9, 0.1))]))
    world.apply("kb_document.upserted", doc(OTHER, chunks=[("Rakibin efsanesi.", axis(1))]))

    found = ask(driver, settings, axis(1))
    assert [f["text"] for f in found] == ["Kulübün efsanesi.", "Puanlar nasıl hesaplanır.", "Başka konu."]
    assert all("Rakibin" not in f["text"] for f in found)
    assert found[0]["score"] == pytest.approx(1.0, abs=1e-6)
    assert set(found[0]) == {"chunkId", "documentId", "text", "title", "sourceUrl", "locale", "score"}


def test_locale_is_a_signal_not_a_filter(world, driver, settings):
    world.apply("kb_document.upserted", doc(locale="en", chunks=[("How points work.", axis(1))]))
    world.apply("kb_document.upserted", doc(locale="tr", chunks=[("Puanlar nasıl işler.", axis(0.95, 0.31))]))
    assert ask(driver, settings, axis(1), locale="tr-TR")[0]["text"] == "Puanlar nasıl işler."
    assert ask(driver, settings, axis(1))[0]["text"] == "How points work."
    assert len(ask(driver, settings, axis(1), locale="de")) == 2


def test_not_yet_valid_or_wrong_model_is_not_found(world, driver, settings, session):
    world.apply("kb_document.upserted", doc(validFrom="2999-01-01T00:00:00Z", chunks=[("Gelecek.", axis(1))]))
    payload = doc(chunks=[("Eski model.", axis(1))])
    world.apply("kb_document.upserted", payload)
    session.run("MATCH (c:KbChunk {documentId: $id}) SET c.embeddingModel = 'old'", id=payload["id"]).consume()
    assert ask(driver, settings, axis(1)) == []


def test_query_is_checked(settings):
    good = {"teamRef": TEAM, "queryEmbedding": {"model": MODEL, "vector": axis(1)}}
    with pytest.raises(knowledge.KnowledgeError) as info:
        knowledge.parse_query(good | {"queryEmbedding": {"model": "other", "vector": axis(1)}}, settings)
    assert info.value.code == "embedding_mismatch"
    for bad in ({}, good | {"teamRef": ""}, good | {"k": 0}, good | {"k": 31}, good | {"locale": 3}):
        with pytest.raises(knowledge.KnowledgeError):
            knowledge.parse_query(bad, settings)
