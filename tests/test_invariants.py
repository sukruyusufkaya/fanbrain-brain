"""Değişmezler: geçerli küçük bir graf temiz çıkar; her bozma kendi kuralını tetikler (mutasyon testi)."""

from __future__ import annotations

import pytest

from brain import invariants

from samples import DIM, MODEL

# Sözleşmeye uyan küçük bir graf: bir taraftar, bir maç, bir olay, bir bilgi, bir maç özeti, bir kulüp belgesi.
VALID_GRAPH = """
CREATE (t:Team {isTest: true, teamRef: 'test-team'})
CREATE (f:Fan {isTest: true, id: 'test-fan-a', teamRef: 'test-team', memoryAi: true, chatMemory: false})
CREATE (g:Fan {isTest: true, id: 'test-fan-b', teamRef: 'test-team', memoryAi: false, chatMemory: false})
CREATE (m:Match {isTest: true, id: 'test-match', kickoffAt: datetime(), status: 'FINISHED', teamRefs: ['test-team']})
CREATE (me:MatchEvent {isTest: true, id: 'test-me', matchId: 'test-match', minute: 67, kind: 'goal'})-[:IN]->(m)
CREATE (f)-[:SUPPORTS]->(t)
CREATE (f)-[:DID]->(e:FanEvent:Personal:Recallable {isTest: true, id: 'test-event', userId: 'test-fan-a',
        teamRef: 'test-team', kind: 'roar', refTable: 'roars', refId: 'r1', matchId: 'test-match',
        visibility: 'private', createdAt: datetime(), text: 'Gol!', embedding: $vec, embeddingModel: $model})
CREATE (e)-[:DURING]->(m), (e)-[:REACTS_TO]->(me)
CREATE (g)-[:DID]->(e2:FanEvent:Personal {isTest: true, id: 'test-event-b', userId: 'test-fan-b',
        teamRef: 'test-team', kind: 'post', refTable: 'posts', refId: 'p1', visibility: 'public', createdAt: datetime()})
CREATE (f)-[:HAS_FACT]->(:FanFact:Personal:Recallable {isTest: true, id: 'test-fact', userId: 'test-fan-a',
        teamRef: 'test-team', text: 'Babamla izlerim', kind: 'ritual', source: 'said'})
CREATE (f)-[:REMEMBERS]->(mm:MatchMemory:Personal:Recallable {isTest: true, id: 'test-fan-a:test-match',
        userId: 'test-fan-a', teamRef: 'test-team', matchId: 'test-match', summary: 'Derbi', builtAt: datetime()})
CREATE (mm)-[:OF]->(m), (mm)-[:HIGHLIGHT]->(e)
CREATE (d:KbDocument {isTest: true, id: 'test-doc', teamRef: 'test-team', locale: 'tr', kind: 'legend',
        approvedBy: 'op', validFrom: datetime()})
CREATE (d)-[:HAS_CHUNK]->(:KbChunk:Recallable {isTest: true, id: 'test-chunk', documentId: 'test-doc',
        teamRef: 'test-team', locale: 'tr', ord: 0, text: 'Efsane'})
CREATE (:Tombstone {key: 'event:test-forgotten', at: datetime()})
"""


@pytest.fixture
def graph(session):
    session.run(VALID_GRAPH, vec=[0.01] * DIM, model=MODEL).consume()
    return session


def _counts(session, settings):
    return invariants.run(session, settings)


def test_valid_graph_is_clean(graph, settings):
    assert {k: v for k, v in _counts(graph, settings).items() if v} == {}


MUTATIONS = {
    "I1_personal_owner": "MATCH (:Fan {id: 'test-fan-a'})-[r:HAS_FACT]->() DELETE r",
    "I2_team_ref": "MATCH (n:FanFact {id: 'test-fact'}) SET n.teamRef = ''",
    "I3_consent_enrichment": "MATCH (n:FanEvent {id: 'test-event-b'}) SET n.emotionLabel = 'joy'",
    "I4_chat_consent": "MATCH (n:FanEvent {id: 'test-event'}) SET n.kind = 'chat'",
    "I5_no_cross_fan": "MATCH (a:FanEvent {id: 'test-event'}), (b:FanEvent {id: 'test-event-b'}) "
                       "CREATE (a)-[:SIMILAR]->(b)",
    "I6_embedding_model": "MATCH (n:FanEvent {id: 'test-event'}) SET n.embeddingModel = 'eski-model'",
    "I7_tombstone": "CREATE (:FanEvent:Personal {isTest: true, id: 'test-forgotten'})",
    "I8_dangling": "MATCH (n:FanEvent {id: 'test-event'})-[r:DURING]->() DELETE r",
    "I9_kb_approved": "MATCH (d:KbDocument {id: 'test-doc'}) REMOVE d.approvedBy",
    "I10_fact_source": "MATCH (n:FanFact {id: 'test-fact'}) SET n.source = 'inferred'",
    "I11_fan_event_kind": "MATCH (n:FanEvent {id: 'test-event'}) SET n.kind = 'dm'",
    "I12_sensitive_has_no_text": "MATCH (n:FanEvent {id: 'test-event'}) SET n.sensitive = true, n.text = 'x'",
    "R_Fan": "MATCH (f:Fan {id: 'test-fan-a'}) REMOVE f.memoryAi",
    "R_MatchEvent": "MATCH (n:MatchEvent {id: 'test-me'}) REMOVE n.minute",
}


@pytest.mark.parametrize("rule", sorted(MUTATIONS))
def test_each_mutation_trips_its_rule(rule, graph, settings):
    before = _counts(graph, settings)[rule]
    graph.run(MUTATIONS[rule]).consume()
    assert _counts(graph, settings)[rule] > before


def test_every_check_has_a_mutation():
    rules = set(invariants.CHECKS)
    assert rules <= set(MUTATIONS), rules - set(MUTATIONS)


def test_required_fields_cover_every_label():
    assert set(invariants.REQUIRED) >= {"Fan", "FanEvent", "FanFact", "MatchMemory", "FanProfile", "KbChunk"}
