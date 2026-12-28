"""Senkron olay işleyicileri (Faz 1): Backend'in giden kutusundan gelen olayları grafa uygular.

Kurallar (sözleşme 01 §5): her olay kendi yazma işleminde uygulanır; aynı ya da eski sürüm yok sayılır (W2);
tombstone'u olan nesne yeniden yaratılmaz (I7); rıza kapanınca türev veri aynı işlemde silinir (W3);
silinen taraftarın hiçbir olayı yeniden işlenmez (W5).
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any, Callable

from neo4j import Driver, ManagedTransaction

from .config import Settings

APPLIED, SKIPPED = "applied", "skipped"

# Zenginleştirme alanları (I3). FanFact.text taraftarın kendi sözü olduğu için rıza kapanınca silinmez.
_EVENT_ENRICHMENT = ("text", "lang", "emotionLabel", "emotionIntensity", "caption", "safety", "sensitive",
                     "enrichModel", "enrichVersion", "enrichSyncVersion")
_ENTITY_MATCH = {
    "player": "MATCH (n:Player {playerRef: ref})",
    "team": "MATCH (n:Team {teamRef: ref})",
    "match": "MATCH (n:Match {id: ref})",
}


class SyncError(Exception):
    """Olay uygulanamadı; Backend aynı olayı daha sonra yeniden dener."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


@dataclass
class BatchResult:
    applied: int = 0
    skipped: int = 0


def fan_tombstone_key(user_id: str, s: Settings) -> str:
    digest = hmac.new(s.hash_salt.encode(), user_id.encode(), hashlib.sha256).hexdigest()[:32]
    return f"fan:{digest}"


def _tombstoned(tx: ManagedTransaction, *keys: str) -> bool:
    row = tx.run("MATCH (t:Tombstone) WHERE t.key IN $keys RETURN count(t) AS c", keys=list(keys)).single()
    return row["c"] > 0


def _tombstone(tx: ManagedTransaction, key: str) -> None:
    tx.run("MERGE (t:Tombstone {key: $key}) ON CREATE SET t.at = datetime()", key=key).consume()


def _fan_exists(tx: ManagedTransaction, user_id: str) -> dict | None:
    row = tx.run("MATCH (f:Fan {id: $id}) RETURN f.memoryAi AS memoryAi, f.chatMemory AS chatMemory",
                 id=user_id).single()
    return dict(row) if row else None


def _apply_consent(tx: ManagedTransaction, user_id: str, memory_ai: bool, chat_memory: bool) -> None:
    """Rıza kapanınca türev veri silinir (W3); açılınca Backend yeniden üretip yollar."""
    if not memory_ai:
        removed = ", ".join(f"e.{p}" for p in _EVENT_ENRICHMENT)
        tx.run(f"MATCH (e:FanEvent {{userId: $u}}) REMOVE {removed}", u=user_id).consume()
        tx.run("MATCH (e:FanEvent {userId: $u})-[r:MENTIONS]->() DELETE r", u=user_id).consume()
        tx.run("MATCH (n:Personal {userId: $u}) REMOVE n.embedding, n.embeddingModel, n:Recallable",
               u=user_id).consume()
        # Maç belleğinin duygu eğrisi zenginleştirmeden gelir (Faz 7).
        tx.run("MATCH (m:MatchMemory {userId: $u}) REMOVE m.emotionCurve", u=user_id).consume()
    if not chat_memory:
        tx.run("MATCH (e:FanEvent {userId: $u, kind: 'chat'}) DETACH DELETE e", u=user_id).consume()


# --- ortak veri -------------------------------------------------------------------------------------------

def _team(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    row = tx.run("""
        MERGE (t:Team {teamRef: $p.teamRef}) WITH t WHERE coalesce(t.syncVersion, -1) < $v
        SET t.shortName = $p.shortName, t.countryCode = $p.countryCode, t.syncVersion = $v
        RETURN count(t) AS c""", p={"shortName": None, "countryCode": None, **p}, v=v).single()
    return APPLIED if row["c"] else SKIPPED


def _player(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    row = tx.run("""
        MERGE (pl:Player {playerRef: $p.playerRef}) WITH pl WHERE coalesce(pl.syncVersion, -1) < $v
        SET pl.name = $p.name, pl.syncVersion = $v
        WITH pl CALL (pl) { MATCH (pl)-[r:PLAYS_FOR]->() DELETE r }
        WITH pl CALL (pl) {
          WITH pl WHERE $p.teamRef IS NOT NULL
          MERGE (t:Team {teamRef: $p.teamRef}) MERGE (pl)-[:PLAYS_FOR]->(t) }
        RETURN count(pl) AS c""", p={"name": None, "teamRef": None, **p}, v=v).single()
    return APPLIED if row["c"] else SKIPPED


def _match(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    row = tx.run("""
        MERGE (m:Match {id: $p.matchId}) WITH m WHERE coalesce(m.syncVersion, -1) < $v
        SET m.kickoffAt = datetime($p.kickoffAt), m.status = $p.status, m.teamRefs = $p.teamRefs,
            m.homeTeamRef = $p.homeTeamRef, m.awayTeamRef = $p.awayTeamRef,
            m.homeScore = $p.homeScore, m.awayScore = $p.awayScore,
            m.finishedAt = CASE WHEN $p.finishedAt IS NULL THEN null ELSE datetime($p.finishedAt) END,
            m.syncVersion = $v
        WITH m CALL (m) { MATCH (m)-[r:HOME|AWAY]->() DELETE r }
        WITH m CALL (m) { WITH m WHERE $p.homeTeamRef IS NOT NULL
          MERGE (t:Team {teamRef: $p.homeTeamRef}) MERGE (m)-[:HOME]->(t) }
        WITH m CALL (m) { WITH m WHERE $p.awayTeamRef IS NOT NULL
          MERGE (t:Team {teamRef: $p.awayTeamRef}) MERGE (m)-[:AWAY]->(t) }
        RETURN count(m) AS c""",
        p={"homeTeamRef": None, "awayTeamRef": None, "homeScore": None, "awayScore": None,
           "finishedAt": None, **p}, v=v).single()
    return APPLIED if row["c"] else SKIPPED


def _match_event(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    if not tx.run("MATCH (m:Match {id: $id}) RETURN m", id=p["matchId"]).single():
        raise SyncError("match_not_found", f"maç {p['matchId']} henüz yok; önce match.upserted")
    row = tx.run("""
        MATCH (m:Match {id: $p.matchId})
        MERGE (e:MatchEvent {id: $p.id}) WITH e, m WHERE coalesce(e.syncVersion, -1) < $v
        SET e.matchId = $p.matchId, e.minute = $p.minute, e.extraMinute = $p.extraMinute, e.kind = $p.kind,
            e.side = $p.side, e.teamRef = $p.teamRef, e.playerRef = $p.playerRef, e.assistRef = $p.assistRef,
            e.syncVersion = $v
        MERGE (e)-[:IN]->(m)
        WITH e CALL (e) { MATCH (e)-[r:BY]->() DELETE r }
        WITH e CALL (e) { WITH e WHERE $p.playerRef IS NOT NULL
          MERGE (pl:Player {playerRef: $p.playerRef}) MERGE (e)-[:BY]->(pl) }
        RETURN count(e) AS c""",
        p={"extraMinute": None, "side": None, "teamRef": None, "playerRef": None, "assistRef": None, **p},
        v=v).single()
    return APPLIED if row["c"] else SKIPPED


# --- taraftar ---------------------------------------------------------------------------------------------

def _fan(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    if _tombstoned(tx, fan_tombstone_key(p["userId"], s)):
        return SKIPPED
    row = tx.run("""
        MERGE (f:Fan {id: $p.userId}) WITH f WHERE coalesce(f.syncVersion, -1) < $v
        SET f.teamRef = $p.teamRef, f.locale = $p.locale, f.memoryAi = $p.memoryAi,
            f.chatMemory = $p.chatMemory, f.syncVersion = $v
        WITH f CALL (f) { MATCH (f)-[r:SUPPORTS]->() DELETE r }
        MERGE (t:Team {teamRef: $p.teamRef}) MERGE (f)-[:SUPPORTS]->(t)
        RETURN count(f) AS c""", p={"locale": None, **p}, v=v).single()
    if not row["c"]:
        return SKIPPED
    _apply_consent(tx, p["userId"], p["memoryAi"], p["chatMemory"])
    return APPLIED


def _consent(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    row = tx.run("""
        MATCH (f:Fan {id: $p.userId}) WHERE coalesce(f.syncVersion, -1) < $v
        SET f.memoryAi = $p.memoryAi, f.chatMemory = $p.chatMemory, f.syncVersion = $v
        RETURN count(f) AS c""", p=p, v=v).single()
    if not row["c"]:
        return SKIPPED  # taraftar yok ya da daha yeni sürüm var; fan.upserted rızayı zaten taşır
    _apply_consent(tx, p["userId"], p["memoryAi"], p["chatMemory"])
    return APPLIED


def delete_fan(tx: ManagedTransaction, user_id: str, s: Settings) -> int:
    """Hesap silme (W5): bütün kişisel düğümler ve Fan düğümü; tombstone kimliğin tuzlu özetidir."""
    removed = tx.run("""
        OPTIONAL MATCH (n:Personal {userId: $u}) DETACH DELETE n RETURN count(n) AS c""", u=user_id).single()["c"]
    removed += tx.run("OPTIONAL MATCH (f:Fan {id: $u}) DETACH DELETE f RETURN count(f) AS c",
                      u=user_id).single()["c"]
    _tombstone(tx, fan_tombstone_key(user_id, s))
    return removed


def _fan_deleted(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    delete_fan(tx, p["userId"], s)
    return APPLIED


def _fan_event(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    if _tombstoned(tx, f"event:{p['id']}", fan_tombstone_key(p["userId"], s)):
        return SKIPPED
    fan = _fan_exists(tx, p["userId"])
    if fan is None:
        raise SyncError("fan_not_found", f"taraftar {p['userId']} henüz yok; önce fan.upserted")
    if p["kind"] == "chat" and fan["chatMemory"] is not True:
        return SKIPPED  # I4: sohbet yalnız ayrı rızayla belleğe girer
    owner = tx.run("MATCH (e:FanEvent {id: $id}) RETURN e.userId AS u", id=p["id"]).single()
    if owner and owner["u"] != p["userId"]:
        raise SyncError("ownership_conflict", f"olay {p['id']} başka bir taraftara ait")
    match_id = p.get("matchId")
    if match_id and not tx.run("MATCH (m:Match {id: $id}) RETURN m", id=match_id).single():
        raise SyncError("match_not_found", f"maç {match_id} henüz yok; önce match.upserted")
    row = tx.run("""
        MATCH (f:Fan {id: $p.userId})
        MERGE (e:FanEvent:Personal {id: $p.id}) WITH f, e WHERE coalesce(e.syncVersion, -1) < $v
        SET e.userId = $p.userId, e.teamRef = $p.teamRef, e.kind = $p.kind, e.refTable = $p.refTable,
            e.refId = $p.refId, e.matchId = $p.matchId, e.minute = $p.minute, e.visibility = $p.visibility,
            e.createdAt = datetime($p.createdAt), e.attrs = $attrs, e.syncVersion = $v
        MERGE (f)-[:DID]->(e)
        WITH e CALL (e) { MATCH (e)-[r:DURING|REACTS_TO]->() DELETE r }
        WITH e CALL (e) { WITH e WHERE $p.matchId IS NOT NULL
          MATCH (m:Match {id: $p.matchId}) MERGE (e)-[:DURING]->(m) }
        WITH e CALL (e) { WITH e WHERE $p.matchEventId IS NOT NULL
          MATCH (me:MatchEvent {id: $p.matchEventId}) MERGE (e)-[:REACTS_TO]->(me) }
        RETURN count(e) AS c""",
        p={"matchId": None, "matchEventId": None, "minute": None, **p},
        attrs=json.dumps(p.get("attrs") or {}, ensure_ascii=False, sort_keys=True), v=v).single()
    return APPLIED if row["c"] else SKIPPED


def _fan_event_deleted(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    tx.run("MATCH (e:FanEvent {id: $id, userId: $u}) DETACH DELETE e", id=p["id"], u=p["userId"]).consume()
    _tombstone(tx, f"event:{p['id']}")
    return APPLIED


def _fan_event_enriched(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    """Perception'ın bir olaydan anladığı (Faz 2). Yalnız memoryAi rızasıyla tutulur (I3)."""
    if _tombstoned(tx, f"event:{p['eventId']}", fan_tombstone_key(p["userId"], s)):
        return SKIPPED
    fan = _fan_exists(tx, p["userId"])
    if fan is None or fan["memoryAi"] is not True:
        return SKIPPED  # rıza yok ya da geri alındı: zenginleştirme tutulmaz
    owner = tx.run("MATCH (e:FanEvent {id: $id}) RETURN e.userId AS u", id=p["eventId"]).single()
    if owner is None:
        return SKIPPED  # olay henüz ya da artık yok; Backend'in süpürmesi ikisini yeniden yollar
    if owner["u"] != p["userId"]:
        raise SyncError("ownership_conflict", f"olay {p['eventId']} başka bir taraftara ait")
    sensitive = bool(p.get("sensitive"))
    emotion = p.get("emotion") or {}
    row = tx.run("""
        MATCH (e:FanEvent {id: $id}) WHERE coalesce(e.enrichSyncVersion, -1) < $v
        SET e.text = $text, e.lang = $lang, e.emotionLabel = $label, e.emotionIntensity = $intensity,
            e.caption = $caption, e.safety = $safety, e.sensitive = $sensitive, e.enrichModel = $model,
            e.enrichVersion = $version, e.enrichSyncVersion = $v
        WITH e CALL (e) { MATCH (e)-[r:MENTIONS]->() DELETE r }
        RETURN count(e) AS c""",
        id=p["eventId"], v=v, lang=p.get("lang"), safety=p.get("safety"), sensitive=sensitive,
        text=None if sensitive else p.get("text"), caption=None if sensitive else p.get("caption"),
        label=None if sensitive else emotion.get("label"), intensity=None if sensitive else emotion.get("intensity"),
        model=p["model"], version=p["version"]).single()
    if not row["c"]:
        return SKIPPED  # aynı ya da daha yeni zenginleştirme zaten var
    emb = p.get("embedding")
    if emb and not sensitive and (p.get("text") or p.get("caption")):
        # Model ve boyut API katmanında denetlendi (embedding_mismatch).
        tx.run("MATCH (e:FanEvent {id: $id}) SET e.embedding = $vector, e.embeddingModel = $model, e:Recallable",
               id=p["eventId"], vector=[float(x) for x in emb["vector"]], model=emb["model"]).consume()
    else:
        # Vektörsüz zenginleştirme: metin değişmiş olabilir, eski vektör yanlış aday üretir.
        tx.run("MATCH (e:FanEvent {id: $id}) REMOVE e.embedding, e.embeddingModel, e:Recallable",
               id=p["eventId"]).consume()
    for kind, match in _ENTITY_MATCH.items():
        refs = sorted({e["id"] for e in p.get("entities") or [] if e["type"] == kind})
        if refs:  # bilinmeyen varlık sessizce atlanır: düğüm yoksa bağ da yok
            tx.run(f"MATCH (e:FanEvent {{id: $id}}) UNWIND $refs AS ref {match} MERGE (e)-[:MENTIONS]->(n)",
                   id=p["eventId"], refs=refs).consume()
    return APPLIED


def _kb_document(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    """Operatör onaylı kulüp bilgisi (Faz 5): belge ve parçaları bütünüyle yeniden yazılır."""
    if _tombstoned(tx, f"kb:{p['id']}"):
        return SKIPPED  # silinmiş belge yeniden yaratılmaz (I7); Backend yeni kimlikle yollar
    chunks = [{"id": c["id"], "ord": c["ord"], "text": c["text"],
               "vector": [float(x) for x in c["embedding"]["vector"]] if c.get("embedding") else None,
               "model": c["embedding"]["model"] if c.get("embedding") else None} for c in p["chunks"]]
    row = tx.run("""
        MERGE (d:KbDocument {id: $p.id}) WITH d WHERE coalesce(d.syncVersion, -1) < $v
        SET d.teamRef = $p.teamRef, d.locale = $p.locale, d.kind = $p.kind, d.title = $p.title,
            d.sourceUrl = $p.sourceUrl, d.approvedBy = $p.approvedBy, d.validFrom = datetime($p.validFrom),
            d.syncVersion = $v
        WITH d CALL (d) { MATCH (d)-[:HAS_CHUNK]->(c:KbChunk) WHERE NOT c.id IN $ids DETACH DELETE c }
        WITH d CALL (d) { MATCH (d)-[r:ABOUT]->() DELETE r }
        WITH d UNWIND $chunks AS ch
        MERGE (c:KbChunk {id: ch.id})
        SET c.documentId = d.id, c.teamRef = d.teamRef, c.locale = d.locale, c.ord = ch.ord, c.text = ch.text,
            c.embedding = ch.vector, c.embeddingModel = ch.model
        MERGE (d)-[:HAS_CHUNK]->(c)
        WITH d, c, ch CALL (c, ch) { WITH c, ch WHERE ch.vector IS NOT NULL SET c:Recallable }
        CALL (c, ch) { WITH c, ch WHERE ch.vector IS NULL REMOVE c:Recallable }
        RETURN count(DISTINCT d) AS c""",
        p={"title": None, "sourceUrl": None, **p}, v=v, ids=[c["id"] for c in chunks], chunks=chunks).single()
    if not row["c"]:
        return SKIPPED
    for kind, match in _ENTITY_MATCH.items():
        refs = sorted({e["id"] for e in p.get("entities") or [] if e["type"] == kind})
        if refs:
            tx.run(f"MATCH (d:KbDocument {{id: $id}}) UNWIND $refs AS ref {match} MERGE (d)-[:ABOUT]->(n)",
                   id=p["id"], refs=refs).consume()
    return APPLIED


def _kb_document_deleted(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    tx.run("MATCH (d:KbDocument {id: $id}) OPTIONAL MATCH (d)-[:HAS_CHUNK]->(c:KbChunk) DETACH DELETE c, d",
           id=p["id"]).consume()
    _tombstone(tx, f"kb:{p['id']}")
    return APPLIED


# --- Faz 7: maç belleği ve profil -----------------------------------------------------------------------

def match_memory_id(user_id: str, match_id: str) -> str:
    """Bir taraftarın bir maçı tek düğümdür; kimlik ikisinden kurulur."""
    return f"{user_id}:{match_id}"


def _match_memory(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    mid = match_memory_id(p["userId"], p["matchId"])
    if _tombstoned(tx, f"match_memory:{mid}", fan_tombstone_key(p["userId"], s)):
        return SKIPPED
    fan = _fan_exists(tx, p["userId"])
    if fan is None:
        raise SyncError("fan_not_found", f"taraftar {p['userId']} henüz yok; önce fan.upserted")
    if not tx.run("MATCH (m:Match {id: $id}) RETURN m", id=p["matchId"]).single():
        raise SyncError("match_not_found", f"maç {p['matchId']} henüz yok; önce match.upserted")
    # Duygu eğrisi zenginleştirmeden gelir: rıza yoksa tutulmaz (W3).
    curve = p.get("emotionCurve") if fan["memoryAi"] is True else None
    row = tx.run("""
        MATCH (f:Fan {id: $p.userId}), (x:Match {id: $p.matchId})
        MERGE (m:MatchMemory:Personal {id: $id}) WITH f, x, m WHERE coalesce(m.syncVersion, -1) < $v
        SET m.userId = $p.userId, m.teamRef = $p.teamRef, m.matchId = $p.matchId, m.summary = $p.summary,
            m.emotionCurve = $curve, m.watchedAt = $p.watchedAt, m.predictionHit = $p.predictionHit,
            m.builtAt = datetime($p.builtAt), m.syncVersion = $v
        MERGE (f)-[:REMEMBERS]->(m) MERGE (m)-[:OF]->(x)
        WITH m CALL (m) { MATCH (m)-[r:HIGHLIGHT]->() DELETE r }
        WITH m CALL (m) { UNWIND $highlights AS eid
          MATCH (e:FanEvent {id: eid, userId: $p.userId}) MERGE (m)-[:HIGHLIGHT]->(e) }
        RETURN count(m) AS c""",
        id=mid, v=v, p={"watchedAt": None, "predictionHit": None, **p},
        curve=json.dumps(curve, ensure_ascii=False) if curve else None,
        highlights=list(p.get("highlights") or [])).single()
    return APPLIED if row["c"] else SKIPPED


def _match_memory_deleted(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    tx.run("MATCH (m:MatchMemory {id: $id, userId: $u}) DETACH DELETE m", id=p["id"], u=p["userId"]).consume()
    _tombstone(tx, f"match_memory:{p['id']}")
    return APPLIED


def _fan_profile(tx: ManagedTransaction, p: dict, v: int, s: Settings) -> str:
    """Davranıştan çıkan kalıcı profil (Faz 7). Her yeniden hesap öncekinin yerine geçer."""
    if _tombstoned(tx, fan_tombstone_key(p["userId"], s)):
        return SKIPPED
    if _fan_exists(tx, p["userId"]) is None:
        raise SyncError("fan_not_found", f"taraftar {p['userId']} henüz yok; önce fan.upserted")
    row = tx.run("""
        MATCH (f:Fan {id: $p.userId})
        MERGE (n:FanProfile:Personal {id: $id}) WITH f, n WHERE coalesce(n.syncVersion, -1) < $v
        SET n.userId = $p.userId, n.teamRef = $p.teamRef, n.traits = $traits, n.evidence = $evidence,
            n.rebuiltAt = datetime($p.rebuiltAt), n.syncVersion = $v
        MERGE (f)-[:HAS_PROFILE]->(n)
        WITH f, n CALL (f) { MATCH (f)-[r:FAVOURS]->() DELETE r }
        WITH f, n CALL (f) { UNWIND $favourites AS fav
          MATCH (pl:Player {playerRef: fav.playerRef})
          MERGE (f)-[r:FAVOURS]->(pl)
          SET r.score = fav.score, r.evidence = fav.evidence,
              r.lastAt = CASE WHEN fav.lastAt IS NULL THEN null ELSE datetime(fav.lastAt) END }
        RETURN count(n) AS c""",
        id=f"{p['userId']}:{p['teamRef']}", v=v, p=p,
        traits=json.dumps(p.get("traits") or {}, ensure_ascii=False, sort_keys=True),
        evidence=json.dumps(p.get("evidence") or {}, ensure_ascii=False, sort_keys=True),
        favourites=[{"evidence": None, "lastAt": None, **f} for f in p.get("favourites") or []]).single()
    return APPLIED if row["c"] else SKIPPED


HANDLERS: dict[str, Callable[[ManagedTransaction, dict, int, Settings], str]] = {
    "fan.upserted": _fan,
    "fan.deleted": _fan_deleted,
    "consent.changed": _consent,
    "team.upserted": _team,
    "player.upserted": _player,
    "match.upserted": _match,
    "match_event.upserted": _match_event,
    "fan_event.upserted": _fan_event,
    "fan_event.deleted": _fan_event_deleted,
    "fan_event.enriched": _fan_event_enriched,
    "match_memory.upserted": _match_memory,
    "match_memory.deleted": _match_memory_deleted,
    "fan_profile.upserted": _fan_profile,
    "kb_document.upserted": _kb_document,
    "kb_document.deleted": _kb_document_deleted,
}


def apply_event(driver: Driver, s: Settings, event: dict[str, Any]) -> str:
    handler = HANDLERS.get(event["type"])
    if handler is None:
        raise SyncError("unsupported_event", f"{event['type']} bu sürümde işlenmiyor")
    with driver.session(database=s.neo4j_database) as session:
        return session.execute_write(handler, event["payload"], event["version"], s)
