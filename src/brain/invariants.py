"""Graf değişmezleri (sözleşme 01 §5). Her kural ihlal sayısını döndüren bir Cypher sorgusudur; hepsi 0 olmalı.

Community'de alan zorunluluğu kısıtı olmadığından §3'teki zorunlu alanlar da burada denetlenir.

    python -m brain.invariants    # ihlal varsa 1 ile çıkar
"""

from __future__ import annotations

import sys

from neo4j import Session

from .config import Settings, load_settings
from .db import make_driver

# Etiket → zorunlu alanlar (sözleşme 01 §3, kalın alanlar).
REQUIRED: dict[str, tuple[str, ...]] = {
    "Fan": ("id", "teamRef", "memoryAi", "chatMemory"),
    "Team": ("teamRef",),
    "Player": ("playerRef",),
    "Match": ("id", "kickoffAt", "status", "teamRefs"),
    "MatchEvent": ("id", "matchId", "minute", "kind"),
    "FanEvent": ("id", "userId", "teamRef", "kind", "refTable", "refId", "visibility", "createdAt"),
    "FanFact": ("id", "userId", "teamRef", "text", "kind", "source"),
    "MatchMemory": ("id", "userId", "teamRef", "matchId", "summary", "builtAt"),
    "FanProfile": ("id", "userId", "teamRef", "rebuiltAt"),
    "KbDocument": ("id", "teamRef", "locale", "kind", "approvedBy", "validFrom"),
    "KbChunk": ("id", "documentId", "teamRef", "locale", "ord", "text"),
    "Tombstone": ("key", "at"),
}

# Kişisel düğümün sahip ilişkisi (I1).
OWNER_RELS = ("DID", "HAS_FACT", "REMEMBERS", "HAS_PROFILE")
# memoryAi kapalıyken bulunamayacak zenginleştirme alanları (I3).
ENRICHMENT_PROPS = ("text", "lang", "emotionLabel", "emotionIntensity", "caption", "safety", "sensitive",
                    "enrichModel", "enrichVersion")
FAN_EVENT_KINDS = ("post", "roar", "reaction", "prediction", "vote", "attendance", "watch", "chat", "feedback")

_owner = "[" + ", ".join(f"'{r}'" for r in OWNER_RELS) + "]"
_enriched = " OR ".join(f"n.{p} IS NOT NULL" for p in ENRICHMENT_PROPS)
_kinds = "[" + ", ".join(f"'{k}'" for k in FAN_EVENT_KINDS) + "]"

CHECKS: dict[str, str] = {
    "I1_personal_owner": f"""
        MATCH (n:Personal)
        WHERE COUNT {{ (f:Fan)-[r]->(n) WHERE type(r) IN {_owner} AND f.id = n.userId }} <> 1
           OR COUNT {{ (:Fan)-[r]->(n) WHERE type(r) IN {_owner} }} <> 1
        RETURN count(n) AS c""",
    "I2_team_ref": """
        MATCH (n) WHERE (n:Personal OR n:KbChunk) AND (n.teamRef IS NULL OR n.teamRef = '')
        RETURN count(n) AS c""",
    "I3_consent_enrichment": f"""
        MATCH (f:Fan)-[]->(n:Personal) WHERE f.memoryAi <> true
          AND (n.embedding IS NOT NULL OR (n:FanEvent AND ({_enriched})))
        RETURN count(n) AS c""",
    "I4_chat_consent": """
        MATCH (f:Fan)-[:DID]->(e:FanEvent {kind: 'chat'}) WHERE f.chatMemory <> true
        RETURN count(e) AS c""",
    "I5_no_cross_fan": """
        MATCH (n:Personal)-[]-(m) WHERE (m:Personal AND m.userId <> n.userId) OR (m:Fan AND m.id <> n.userId)
        RETURN count(n) AS c""",
    "I6_embedding_model": """
        MATCH (n:Recallable) WHERE n.embedding IS NOT NULL
          AND (n.embeddingModel IS NULL OR n.embeddingModel <> $model OR size(n.embedding) <> $dim)
        RETURN count(n) AS c""",
    "I7_tombstone": """
        MATCH (t:Tombstone)
        WITH t, split(t.key, ':')[0] AS kind, substring(t.key, size(split(t.key, ':')[0]) + 1) AS oid
        OPTIONAL MATCH (n:FanEvent|FanFact|MatchMemory) WHERE n.id = oid
          AND ((kind = 'event' AND n:FanEvent) OR (kind = 'fact' AND n:FanFact)
               OR (kind = 'match_memory' AND n:MatchMemory))
        WITH t, count(n) AS alive
        WHERE alive > 0 OR any(k IN keys(t) WHERE NOT k IN ['key', 'at'])
        RETURN count(t) AS c""",
    "I8_dangling": """
        CALL () {
          MATCH (e:FanEvent) WHERE e.matchId IS NOT NULL AND NOT (e)-[:DURING]->(:Match {id: e.matchId})
          RETURN count(e) AS c
          UNION ALL
          MATCH (e:MatchEvent) WHERE NOT (e)-[:IN]->(:Match {id: e.matchId})
          RETURN count(e) AS c
          UNION ALL
          MATCH (m:MatchMemory) WHERE NOT (m)-[:OF]->(:Match {id: m.matchId})
          RETURN count(m) AS c
        }
        RETURN sum(c) AS c""",
    "I9_kb_approved": """
        MATCH (c:KbChunk) WHERE NOT EXISTS {
          MATCH (d:KbDocument {id: c.documentId})-[:HAS_CHUNK]->(c) WHERE d.approvedBy IS NOT NULL }
        RETURN count(c) AS c""",
    "I10_fact_source": """
        MATCH (n:FanFact) WHERE NOT n.source IN ['said', 'confirmed']
        RETURN count(n) AS c""",
    "I11_fan_event_kind": f"""
        MATCH (n:FanEvent) WHERE NOT n.kind IN {_kinds} OR NOT n.visibility IN ['private', 'public']
        RETURN count(n) AS c""",
    # Hassas işaretli olayda metin, açıklama ve duygu tutulmaz (sağlık, din, siyaset, cinsel yönelim, mali durum).
    "I12_sensitive_has_no_text": """
        MATCH (n:FanEvent {sensitive: true})
        WHERE n.text IS NOT NULL OR n.caption IS NOT NULL OR n.emotionLabel IS NOT NULL
        RETURN count(n) AS c""",
}


def required_checks() -> dict[str, str]:
    out: dict[str, str] = {}
    for label, props in REQUIRED.items():
        missing = " OR ".join(f"n.{p} IS NULL" for p in props)
        out[f"R_{label}"] = f"MATCH (n:{label}) WHERE {missing} RETURN count(n) AS c"
    return out


def run(session: Session, s: Settings) -> dict[str, int]:
    """Bütün kurallar için ihlal sayısı (0 olanlar dahil)."""
    params = {"model": s.embedding_model, "dim": s.embedding_dim}
    return {name: session.run(query, **params).single()["c"]
            for name, query in {**CHECKS, **required_checks()}.items()}


def violations(session: Session, s: Settings) -> dict[str, int]:
    return {k: v for k, v in run(session, s).items() if v}


def main() -> None:
    s = load_settings()
    with make_driver(s) as driver, driver.session(database=s.neo4j_database) as session:
        results = run(session, s)
    for name, count in results.items():
        print(f"{'OK ' if count == 0 else 'IHLAL'} {name}: {count}")
    sys.exit(1 if any(results.values()) else 0)


if __name__ == "__main__":
    main()
