"""Testler `.env`'deki yerel Neo4j'ye karşı koşar (`docker compose up -d neo4j`).

Testlerin yazdığı veri ya `isTest: true` taşır ya da `test-` önekli takım/oyuncu kimlikleri kullanır; her testten
sonra silinir. Test süresince yazılan tombstone'lar da silinir. Başka veriye dokunulmaz.
"""

from __future__ import annotations

import dataclasses

import pytest

from brain.config import load_settings
from brain.db import make_driver
from brain.migrate import migrate

from samples import DIM, MODEL

CLEANUP = """
MATCH (n) WHERE n.isTest = true
   OR (n.teamRef IS NOT NULL AND n.teamRef STARTS WITH 'test-')
   OR (n.playerRef IS NOT NULL AND n.playerRef STARTS WITH 'test-')
   OR (n:Match AND any(t IN coalesce(n.teamRefs, []) WHERE t STARTS WITH 'test-'))
   OR (n:Match AND (n.homeTeamRef STARTS WITH 'test-' OR n.awayTeamRef STARTS WITH 'test-'))
OPTIONAL MATCH (e:MatchEvent) WHERE n:Match AND e.matchId = n.id
DETACH DELETE e, n
"""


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


@pytest.fixture(autouse=True)
def cleanup(driver, settings):
    with driver.session(database=settings.neo4j_database) as s:
        started = s.run("RETURN datetime() AS t").single()["t"]
    yield
    with driver.session(database=settings.neo4j_database) as s:
        s.run(CLEANUP).consume()
        s.run("MATCH (t:Tombstone) WHERE t.at >= $t OR t.key STARTS WITH 'event:test-' DELETE t",
              t=started).consume()


@pytest.fixture
def session(driver, settings):
    with driver.session(database=settings.neo4j_database) as s:
        yield s
