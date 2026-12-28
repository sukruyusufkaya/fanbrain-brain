"""Faz 1 olay işleyicileri: graf biçimi, sıra ve tekrar, tombstone, rıza ve silme."""

from __future__ import annotations

import uuid

import pytest

from brain import invariants, sync

from samples import TS, envelope

TEAM, RIVAL, PLAYER = "test-team", "test-rival", "test-p-10"


def uid() -> str:
    return str(uuid.uuid4())


class World:
    """Sözleşmeye uyan olayları kısa yoldan üretir ve uygular."""

    def __init__(self, driver, settings):
        self.driver, self.settings = driver, settings
        self.user, self.match, self.match_event = uid(), uid(), uid()

    def apply(self, type_: str, payload: dict, version: int = 1) -> str:
        return sync.apply_event(self.driver, self.settings, envelope(type_, payload, version))

    def fan(self, version: int = 1, **over) -> str:
        return self.apply("fan.upserted", {"userId": self.user, "teamRef": TEAM, "locale": "tr",
                                           "memoryAi": True, "chatMemory": False, **over}, version)

    def match_world(self) -> None:
        self.apply("team.upserted", {"teamRef": TEAM, "shortName": "T", "countryCode": "TR"})
        self.apply("player.upserted", {"playerRef": PLAYER, "name": "Oyuncu", "teamRef": TEAM})
        self.apply("match.upserted", {"matchId": self.match, "kickoffAt": TS, "status": "LIVE",
                                      "homeTeamRef": TEAM, "awayTeamRef": RIVAL, "teamRefs": [TEAM],
                                      "homeScore": 1, "awayScore": 0, "finishedAt": None})
        self.apply("match_event.upserted", {"id": self.match_event, "matchId": self.match, "minute": 67,
                                            "kind": "goal", "side": "home", "teamRef": TEAM,
                                            "playerRef": PLAYER, "assistRef": None})

    def event(self, event_id: str | None = None, version: int = 1, **over) -> tuple[str, str]:
        event_id = event_id or uid()
        payload = {"id": event_id, "userId": self.user, "teamRef": TEAM, "kind": "reaction",
                   "refTable": "match_reactions", "refId": uid(), "matchId": self.match,
                   "matchEventId": self.match_event, "minute": 67, "visibility": "private",
                   "createdAt": TS, "attrs": {"emoji": "🔥"}, **over}
        return event_id, self.apply("fan_event.upserted", payload, version)


@pytest.fixture
def world(driver, settings):
    return World(driver, settings)


def one(session, query, **params):
    return session.run(query, **params).single()


def clean(session, settings):
    assert invariants.violations(session, settings) == {}


def test_full_world_has_the_contract_shape(world, session, settings):
    world.match_world()
    assert world.fan() == sync.APPLIED
    event_id, outcome = world.event()
    assert outcome == sync.APPLIED
    row = one(session, """
        MATCH (f:Fan {id: $u})-[:SUPPORTS]->(:Team {teamRef: $t})
        MATCH (f)-[:DID]->(e:FanEvent:Personal {id: $e})-[:DURING]->(m:Match {id: $m})
        MATCH (e)-[:REACTS_TO]->(me:MatchEvent)-[:IN]->(m), (me)-[:BY]->(:Player {playerRef: $p})
        MATCH (m)-[:HOME]->(:Team {teamRef: $t}), (m)-[:AWAY]->(:Team {teamRef: $r})
        RETURN e.attrs AS attrs, e.createdAt AS created""",
        u=world.user, t=TEAM, e=event_id, m=world.match, p=PLAYER, r=RIVAL)
    assert row is not None
    assert row["attrs"] == '{"emoji": "🔥"}'
    clean(session, settings)


def test_replay_is_idempotent(world, session):
    world.match_world()
    world.fan()
    event_id, _ = world.event()
    before = one(session, "MATCH (n) RETURN count(n) AS c")["c"]
    assert world.fan() == sync.SKIPPED
    assert world.event(event_id)[1] == sync.SKIPPED
    world.match_world()
    assert one(session, "MATCH (n) RETURN count(n) AS c")["c"] == before


def test_stale_version_is_ignored(world, session):
    world.fan(version=5, teamRef=TEAM)
    assert world.fan(version=3, teamRef=RIVAL) == sync.SKIPPED
    assert one(session, "MATCH (f:Fan {id: $u}) RETURN f.teamRef AS t", u=world.user)["t"] == TEAM
    assert world.fan(version=6, teamRef=RIVAL) == sync.APPLIED
    teams = [r["t"] for r in session.run("MATCH (:Fan {id: $u})-[:SUPPORTS]->(t) RETURN t.teamRef AS t",
                                         u=world.user)]
    assert teams == [RIVAL]


def test_out_of_order_events_are_refused_for_retry(world):
    with pytest.raises(sync.SyncError) as info:
        world.event()
    assert info.value.code == "fan_not_found"
    world.fan()
    with pytest.raises(sync.SyncError) as info:
        world.event()
    assert info.value.code == "match_not_found"
    with pytest.raises(sync.SyncError) as info:
        world.apply("match_event.upserted", {"id": uid(), "matchId": uid(), "minute": 1, "kind": "goal"})
    assert info.value.code == "match_not_found"


def test_event_without_match(world, session, settings):
    world.fan()
    event_id, outcome = world.event(kind="post", refTable="posts", matchId=None, matchEventId=None, minute=None)
    assert outcome == sync.APPLIED
    assert one(session, "MATCH (e:FanEvent {id: $e}) RETURN COUNT { (e)-->(:Match) } AS c", e=event_id)["c"] == 0
    clean(session, settings)


def test_deleted_event_never_comes_back(world, session, settings):
    world.match_world()
    world.fan()
    event_id, _ = world.event()
    world.apply("fan_event.deleted", {"id": event_id, "userId": world.user})
    assert one(session, "MATCH (e:FanEvent {id: $e}) RETURN count(e) AS c", e=event_id)["c"] == 0
    assert world.event(event_id, version=9)[1] == sync.SKIPPED
    assert one(session, "MATCH (e:FanEvent {id: $e}) RETURN count(e) AS c", e=event_id)["c"] == 0
    clean(session, settings)


def test_other_fans_event_is_not_deleted_or_taken(world, driver, settings, session):
    world.match_world()
    world.fan()
    event_id, _ = world.event()
    other = World(driver, settings)
    other.match, other.match_event = world.match, world.match_event
    other.fan()
    other.apply("fan_event.deleted", {"id": event_id, "userId": other.user})
    assert one(session, "MATCH (e:FanEvent {id: $e}) RETURN e.userId AS u", e=event_id)["u"] == world.user
    session.run("MATCH (t:Tombstone {key: $k}) DELETE t", k=f"event:{event_id}").consume()
    with pytest.raises(sync.SyncError) as info:
        other.event(event_id, version=2)
    assert info.value.code == "ownership_conflict"


def test_account_deletion_removes_everything_and_blocks_replay(world, session, settings):
    world.match_world()
    world.fan()
    world.event()
    world.event(kind="post", refTable="posts", matchId=None, matchEventId=None, minute=None)
    world.apply("fan.deleted", {"userId": world.user})
    assert one(session, "MATCH (n) WHERE n.userId = $u OR (n:Fan AND n.id = $u) RETURN count(n) AS c",
               u=world.user)["c"] == 0
    assert world.fan(version=99) == sync.SKIPPED
    # Gecikmiş olay hata değil, atlanır: giden kutusu silinmiş taraftar için sonsuza dek yeniden denemesin.
    assert world.event()[1] == sync.SKIPPED
    key = sync.fan_tombstone_key(world.user, settings)
    tomb = one(session, "MATCH (t:Tombstone {key: $k}) RETURN keys(t) AS ks", k=key)
    assert sorted(tomb["ks"]) == ["at", "key"] and world.user not in key
    clean(session, settings)


def test_memory_consent_revocation_strips_enrichment(world, session, settings):
    world.match_world()
    world.fan()
    event_id, _ = world.event()
    # Faz 2'nin zenginleştirmesini taklit et.
    session.run("MATCH (e:FanEvent {id: $e}) SET e:Recallable, e.text = 'Gol!', e.emotionLabel = 'joy', "
                "e.embedding = [0.1, 0.2], e.embeddingModel = 'm' "
                "WITH e MATCH (p:Player {playerRef: $p}) MERGE (e)-[:MENTIONS]->(p)", e=event_id, p=PLAYER).consume()
    assert world.apply("consent.changed", {"userId": world.user, "memoryAi": False, "chatMemory": False},
                       version=2) == sync.APPLIED
    row = one(session, "MATCH (e:FanEvent {id: $e}) RETURN e.text AS t, e.embedding AS v, e:Recallable AS r, "
                       "COUNT { (e)-[:MENTIONS]->() } AS m", e=event_id)
    assert (row["t"], row["v"], row["r"], row["m"]) == (None, None, False, 0)
    clean(session, settings)


def test_chat_needs_its_own_consent(world, session, settings):
    world.fan(chatMemory=False)
    chat = {"kind": "chat", "refTable": "chat_messages", "matchId": None, "matchEventId": None, "minute": None}
    assert world.event(**chat)[1] == sync.SKIPPED
    world.fan(version=2, chatMemory=True)
    chat_id, outcome = world.event(**chat)
    assert outcome == sync.APPLIED
    world.apply("consent.changed", {"userId": world.user, "memoryAi": True, "chatMemory": False}, version=3)
    assert one(session, "MATCH (e:FanEvent {id: $e}) RETURN count(e) AS c", e=chat_id)["c"] == 0
    clean(session, settings)


def test_later_phase_types_are_refused(world):
    with pytest.raises(sync.SyncError) as info:
        world.apply("fan_fact.upserted", {"id": uid(), "userId": world.user, "teamRef": TEAM, "text": "x",
                                          "kind": "ritual", "source": "said"})
    assert info.value.code == "unsupported_event"


# --- Faz 2: Perception ----------------------------------------------------------------------------------

def enrichment(world, event_id: str, **over) -> dict:
    return {"eventId": event_id, "userId": world.user, "text": "Golü gördün mü!", "lang": "tr",
            "emotion": {"label": "joy", "intensity": 0.9},
            "entities": [{"type": "player", "id": PLAYER}, {"type": "match", "id": world.match},
                         {"type": "player", "id": "test-unknown-player"}],
            "caption": None, "safety": "ok", "sensitive": False, "model": "small-model",
            "version": "perception-v1", **over}


def test_enrichment_sets_meaning_and_mentions(world, session, settings):
    world.match_world()
    world.fan()
    event_id, _ = world.event()
    assert world.apply("fan_event.enriched", enrichment(world, event_id)) == sync.APPLIED
    row = one(session, """MATCH (e:FanEvent {id: $e}) RETURN e.text AS t, e.lang AS l, e.emotionLabel AS el,
                          e.emotionIntensity AS ei, e.enrichVersion AS v,
                          [(e)-[:MENTIONS]->(n) | coalesce(n.playerRef, n.id)] AS m""", e=event_id)
    assert (row["t"], row["l"], row["el"], row["ei"], row["v"]) == ("Golü gördün mü!", "tr", "joy", 0.9,
                                                                    "perception-v1")
    assert sorted(row["m"]) == sorted([PLAYER, world.match])  # bilinmeyen oyuncu bağ kurmaz
    clean(session, settings)


def test_enrichment_replaces_the_previous_one_and_ignores_stale(world, session, settings):
    world.match_world()
    world.fan()
    event_id, _ = world.event()
    world.apply("fan_event.enriched", enrichment(world, event_id), version=5)
    assert world.apply("fan_event.enriched", enrichment(world, event_id, text="eski"), version=4) == sync.SKIPPED
    world.apply("fan_event.enriched", enrichment(world, event_id, text="Yeni", entities=[]), version=6)
    row = one(session, "MATCH (e:FanEvent {id: $e}) RETURN e.text AS t, COUNT { (e)-[:MENTIONS]->() } AS m",
              e=event_id)
    assert (row["t"], row["m"]) == ("Yeni", 0)
    clean(session, settings)


def test_enrichment_needs_memory_consent(world, session, settings):
    world.match_world()
    world.fan(memoryAi=False)
    event_id, _ = world.event()
    assert world.apply("fan_event.enriched", enrichment(world, event_id)) == sync.SKIPPED
    assert one(session, "MATCH (e:FanEvent {id: $e}) RETURN e.text AS t", e=event_id)["t"] is None
    clean(session, settings)


def test_sensitive_enrichment_keeps_no_text(world, session, settings):
    world.match_world()
    world.fan()
    event_id, _ = world.event()
    world.apply("fan_event.enriched", enrichment(world, event_id, sensitive=True, caption="x"))
    row = one(session, "MATCH (e:FanEvent {id: $e}) RETURN e.text AS t, e.caption AS c, e.emotionLabel AS el, "
                       "e.sensitive AS s", e=event_id)
    assert (row["t"], row["c"], row["el"], row["s"]) == (None, None, None, True)
    clean(session, settings)


def test_enrichment_of_a_missing_or_deleted_event_is_skipped(world, session, settings):
    world.match_world()
    world.fan()
    assert world.apply("fan_event.enriched", enrichment(world, uid())) == sync.SKIPPED
    event_id, _ = world.event()
    world.apply("fan_event.deleted", {"id": event_id, "userId": world.user})
    assert world.apply("fan_event.enriched", enrichment(world, event_id)) == sync.SKIPPED
    clean(session, settings)


def test_consent_regained_accepts_a_fresh_enrichment(world, session, settings):
    world.match_world()
    world.fan()
    event_id, _ = world.event()
    world.apply("fan_event.enriched", enrichment(world, event_id), version=9)
    world.apply("consent.changed", {"userId": world.user, "memoryAi": False, "chatMemory": False}, version=2)
    world.apply("consent.changed", {"userId": world.user, "memoryAi": True, "chatMemory": False}, version=3)
    # Rıza geri alınınca sürüm de silindi: yeniden üretilen zenginleştirme daha küçük sürümle de girer.
    assert world.apply("fan_event.enriched", enrichment(world, event_id), version=1) == sync.APPLIED
    clean(session, settings)


# --- Faz 7: maç belleği ve profil -----------------------------------------------------------------------

def memory(world, **over) -> dict:
    return {"userId": world.user, "matchId": world.match, "teamRef": TEAM, "summary": "T 1-0 R; 1 tepki.",
            "emotionCurve": [{"minute": 67, "label": "joy", "intensity": 0.9}], "highlights": [],
            "watchedAt": "STADIUM", "predictionHit": True, "builtAt": TS, **over}


def test_match_memory_links_fan_match_and_highlights(world, session, settings):
    world.match_world()
    world.fan()
    event_id, _ = world.event()
    assert world.apply("match_memory.upserted", memory(world, highlights=[event_id, uid()])) == sync.APPLIED
    mid = sync.match_memory_id(world.user, world.match)
    row = one(session, "MATCH (:Fan {id: $u})-[:REMEMBERS]->(m:MatchMemory {id: $id})-[:OF]->(:Match {id: $x}) "
                       "RETURN m.summary AS s, m.emotionCurve AS c, COUNT { (m)-[:HIGHLIGHT]->() } AS h",
              u=world.user, id=mid, x=world.match)
    # Bilinmeyen olay kimliği bağ kurmaz.
    assert (row["s"], row["h"]) == ("T 1-0 R; 1 tepki.", 1) and "joy" in row["c"]
    # Eski sürüm yok sayılır, yenisi bağları baştan kurar.
    assert world.apply("match_memory.upserted", memory(world, summary="eski"), version=0) == sync.SKIPPED
    world.apply("match_memory.upserted", memory(world, summary="yeni"), version=2)
    row = one(session, "MATCH (m:MatchMemory {id: $id}) RETURN m.summary AS s, COUNT { (m)-[:HIGHLIGHT]->() } AS h",
              id=mid)
    assert (row["s"], row["h"]) == ("yeni", 0)
    clean(session, settings)


def test_match_memory_needs_the_match_and_keeps_no_curve_without_consent(world, session, settings):
    world.fan(memoryAi=False)
    with pytest.raises(sync.SyncError) as info:
        world.apply("match_memory.upserted", memory(world))
    assert info.value.code == "match_not_found"
    world.match_world()
    world.apply("match_memory.upserted", memory(world))
    row = one(session, "MATCH (m:MatchMemory {id: $id}) RETURN m.emotionCurve AS c",
              id=sync.match_memory_id(world.user, world.match))
    assert row["c"] is None
    clean(session, settings)


def test_consent_revocation_strips_the_curve(world, session, settings):
    world.match_world()
    world.fan()
    world.apply("match_memory.upserted", memory(world))
    world.apply("consent.changed", {"userId": world.user, "memoryAi": False, "chatMemory": False}, version=2)
    row = one(session, "MATCH (m:MatchMemory {userId: $u}) RETURN m.emotionCurve AS c, m.summary AS s", u=world.user)
    assert row["c"] is None and row["s"]
    clean(session, settings)


def test_deleted_match_memory_never_comes_back(world, session, settings):
    world.match_world()
    world.fan()
    world.apply("match_memory.upserted", memory(world))
    mid = sync.match_memory_id(world.user, world.match)
    world.apply("match_memory.deleted", {"id": mid, "userId": world.user})
    assert world.apply("match_memory.upserted", memory(world), version=9) == sync.SKIPPED
    assert one(session, "MATCH (m:MatchMemory {userId: $u}) RETURN count(m) AS c", u=world.user)["c"] == 0
    clean(session, settings)


def profile(world, **over) -> dict:
    return {"userId": world.user, "teamRef": TEAM, "traits": {"watchHabit": "ground"},
            "evidence": {"watchHabit": {"count": 3, "lastAt": TS}},
            "favourites": [{"playerRef": PLAYER, "score": 0.8, "evidence": 4, "lastAt": TS},
                           {"playerRef": "test-unknown-player", "score": 0.2}],
            "rebuiltAt": TS, **over}


def test_profile_replaces_itself_and_its_favourites(world, session, settings):
    world.match_world()
    world.fan()
    assert world.apply("fan_profile.upserted", profile(world)) == sync.APPLIED
    row = one(session, "MATCH (f:Fan {id: $u})-[:HAS_PROFILE]->(p:FanProfile) "
                       "RETURN p.id AS id, p.traits AS t, COUNT { (f)-[:FAVOURS]->() } AS fav", u=world.user)
    assert row["id"] == f"{world.user}:{TEAM}" and "ground" in row["t"] and row["fav"] == 1
    world.apply("fan_profile.upserted", profile(world, traits={}, favourites=[]), version=2)
    row = one(session, "MATCH (f:Fan {id: $u})-[:HAS_PROFILE]->(p:FanProfile) "
                       "RETURN p.traits AS t, COUNT { (f)-[:FAVOURS]->() } AS fav", u=world.user)
    assert (row["t"], row["fav"]) == ("{}", 0)
    world.apply("fan.deleted", {"userId": world.user}, version=3)
    assert world.apply("fan_profile.upserted", profile(world), version=4) == sync.SKIPPED
    assert one(session, "MATCH (p:FanProfile {userId: $u}) RETURN count(p) AS c", u=world.user)["c"] == 0
    clean(session, settings)
