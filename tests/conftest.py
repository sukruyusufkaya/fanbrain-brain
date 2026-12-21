"""Testler `.env`'deki yerel Neo4j'ye karşı koşar (`docker compose up -d neo4j`, `python -m brain.migrate`).

Testlerin yazdığı her düğüm `isTest: true` taşır (tombstone'lar `event:test-` anahtarı) ve her testten sonra
silinir; başka veriye dokunulmaz.
"""

from __future__ import annotations

import dataclasses

import pytest

from brain.config import load_settings
from brain.db import make_driver
from brain.migrate import migrate

from samples import DIM, MODEL


@pytest.fixture(scope="session")
def settings():
    s = load_settings()
    # Örnekler sözleşmedeki varsayılan model ve boyutla yazıldı.
    return dataclasses.replace(s, embedding_model=MODEL, embedding_dim=DIM)


@pytest.fixture(scope="session")
def driver(settings):
    d = make_driver(settings)
    with d.session(database=settings.neo4j_database) as s:
        migrate(s, settings)
    yield d
    d.close()


@pytest.fixture
def session(driver, settings):
    with driver.session(database=settings.neo4j_database) as s:
        yield s
        s.run("MATCH (n {isTest: true}) DETACH DELETE n").consume()
        # Tombstone yalnız key ve at taşıyabilir (I7); test tombstone'ları anahtar önekiyle silinir.
        s.run("MATCH (t:Tombstone) WHERE t.key STARTS WITH 'event:test-' DELETE t").consume()
