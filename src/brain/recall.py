"""Belgedeki `recall()` (Faz 3): taraftarın kendi anıları, anlama, yakınlığa ve konuya göre sıralı.

Sert filtre `userId` ve rızadır; başka taraftarın düğümü asla aday olmaz (grafik şeması §6).
Taraftar başına düğüm az olduğundan vektör indeksi yok: `(:Fan)-[:DID]->` üzerinden tam kNN.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from neo4j import ManagedTransaction

from .config import Settings

# Ağırlıklar (açık karar D4: recall@k ölçümüyle ayarlanır).
# Gerçek embedding'lerde ilgili ve ilgisiz anının cosine farkı küçüktür (0,05 gibi);
# ham cosine'e yenilik eklemek yeniyi her şeyin önüne geçirir. Bu yüzden:
# - anlam, taraftarın anı havuzunda en yakına göre 0..1 ölçeklenir (`relevance`);
# - yenilik bu ilgiyle çarpılır: ilgili anılar arasında yeniyi öne alır, ilgisizi kaldırmaz.
W_RELEVANCE, W_RECENCY, W_ENTITY = 0.70, 0.15, 0.15
RECENCY_DAYS = 180.0
# Havuzdaki cosine aralığı bundan darsa anılar anlamca ayrışmıyor sayılır: yenilik karar verir.
MIN_SPREAD = 0.05
SAME_MATCH, SAME_PLAYER = 1.0, 0.5
MAX_K = 50


class RecallError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class RecallQuery:
    user_id: str
    team_ref: str
    vector: list[float]
    match_id: str | None
    player_refs: list[str]
    limit: int


def parse_query(body: Any, s: Settings) -> RecallQuery | None:
    """Geçersiz istekte RecallError; aranacak tür yoksa None (boş yanıt)."""
    if not isinstance(body, dict):
        raise RecallError("invalid_request", "gövde nesne olmalı")
    user_id, team_ref = body.get("userId"), body.get("teamRef")
    if not isinstance(user_id, str) or not isinstance(team_ref, str) or not team_ref:
        raise RecallError("invalid_request", "userId ve teamRef gerekli")
    kinds = body.get("kinds") or ["event", "fact", "match_memory"]
    if "event" not in kinds:
        return None  # taraftar bilgisi ve maç anısı Faz 7'de gelir
    emb = body.get("queryEmbedding")
    if not isinstance(emb, dict) or not isinstance(emb.get("vector"), list):
        raise RecallError("invalid_request", "queryEmbedding gerekli")
    if emb.get("model") != s.embedding_model or len(emb["vector"]) != s.embedding_dim:
        raise RecallError("embedding_mismatch",
                          f"beklenen {s.embedding_model}@{s.embedding_dim}, gelen {emb.get('model')}@{len(emb['vector'])}")
    k = body.get("k", 6)
    candidates = body.get("candidates")
    limit = candidates if isinstance(candidates, int) and candidates > 0 else k
    if not isinstance(limit, int) or not 1 <= limit <= MAX_K:
        raise RecallError("invalid_request", f"k 1..{MAX_K} olmalı")
    players = body.get("playerRefs") or []
    match_id = body.get("matchId")
    return RecallQuery(user_id, team_ref, [float(x) for x in emb["vector"]],
                       match_id if isinstance(match_id, str) else None,
                       [p for p in players if isinstance(p, str)], limit)


def recall(tx: ManagedTransaction, q: RecallQuery, s: Settings) -> list[dict]:
    rows = tx.run(f"""
        MATCH (f:Fan {{id: $u}}) WHERE f.memoryAi = true
        MATCH (f)-[:DID]->(e:FanEvent:Recallable)
        WHERE e.userId = $u AND e.teamRef = $team AND e.embeddingModel = $model
          AND coalesce(e.sensitive, false) = false AND coalesce(e.text, e.caption) IS NOT NULL
        WITH e, vector.similarity.cosine(e.embedding, $vector) AS cosine,
             CASE WHEN e.createdAt > datetime() THEN 0
                  ELSE duration.inSeconds(e.createdAt, datetime()).seconds / 86400.0 END AS days
        WITH collect({{e: e, cosine: cosine, days: days}}) AS pool
        WITH pool, reduce(hi = -1.0, r IN pool | CASE WHEN r.cosine > hi THEN r.cosine ELSE hi END) AS best,
                   reduce(lo = 1.0, r IN pool | CASE WHEN r.cosine < lo THEN r.cosine ELSE lo END) AS worst
        UNWIND pool AS r
        WITH r.e AS e, r.cosine AS cosine, exp(-r.days / {RECENCY_DAYS}) AS recency,
             1.0 - (best - r.cosine) / CASE WHEN best - worst > {MIN_SPREAD} THEN best - worst
                                            ELSE {MIN_SPREAD} END AS relevance
        WITH e, cosine, recency, relevance,
             CASE WHEN $match IS NOT NULL AND e.matchId = $match THEN {SAME_MATCH}
                  WHEN size($players) > 0 AND EXISTS {{ (e)-[:MENTIONS]->(p:Player) WHERE p.playerRef IN $players }}
                  THEN {SAME_PLAYER} ELSE 0.0 END AS entity
        RETURN e.id AS id, coalesce(e.text, e.caption) AS text, e.createdAt AS at, e.matchId AS matchId,
               cosine, recency, relevance, entity,
               {W_RELEVANCE} * relevance + {W_RECENCY} * recency * relevance + {W_ENTITY} * entity AS score
        ORDER BY score DESC, at DESC LIMIT $limit""",
        u=q.user_id, team=q.team_ref, model=s.embedding_model, vector=q.vector,
        match=q.match_id, players=q.player_refs, limit=q.limit)
    return [{
        "ownerType": "event", "ownerId": r["id"], "text": r["text"],
        "when": r["at"].iso_format(), "matchId": r["matchId"], "score": round(r["score"], 6),
        "signals": {"cosine": round(r["cosine"], 6), "recency": round(r["recency"], 6),
                    "relevance": round(r["relevance"], 6), "entity": r["entity"]},
    } for r in rows]
