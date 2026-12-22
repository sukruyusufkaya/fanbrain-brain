"""Belgedeki `KnowledgeService.search()` (Faz 5): kulübün operatör onaylı bilgisi, anlama göre sıralı.

Sert filtre kulüptür (`teamRef`) ve onaydır; uygulamanın bütün kulüplere ortak bilgisi `APP_TEAM` altında durur ve
her kulübün aramasına girer. `locale` sert filtre değil, küçük bir sıralama sinyalidir (grafik şeması §6).
Kulüp başına parça sayısı küçük olduğundan tam kNN yapılır; `kb_chunk_embedding` indeksi büyüyen kulüpler için
hazır durur.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from neo4j import ManagedTransaction

from .config import Settings

APP_TEAM = "_app"
SAME_LOCALE = 0.10
MAX_K = 30


class KnowledgeError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class KnowledgeQuery:
    team_ref: str
    locale: str | None
    vector: list[float]
    limit: int


def parse_query(body: Any, s: Settings) -> KnowledgeQuery:
    if not isinstance(body, dict):
        raise KnowledgeError("invalid_request", "gövde nesne olmalı")
    team_ref, locale = body.get("teamRef"), body.get("locale")
    if not isinstance(team_ref, str) or not team_ref:
        raise KnowledgeError("invalid_request", "teamRef gerekli")
    if locale is not None and not isinstance(locale, str):
        raise KnowledgeError("invalid_request", "locale metin olmalı")
    emb = body.get("queryEmbedding")
    if not isinstance(emb, dict) or not isinstance(emb.get("vector"), list):
        raise KnowledgeError("invalid_request", "queryEmbedding gerekli")
    if emb.get("model") != s.embedding_model or len(emb["vector"]) != s.embedding_dim:
        raise KnowledgeError("embedding_mismatch", f"beklenen {s.embedding_model}@{s.embedding_dim}, "
                                                   f"gelen {emb.get('model')}@{len(emb['vector'])}")
    k = body.get("k", 6)
    if not isinstance(k, int) or isinstance(k, bool) or not 1 <= k <= MAX_K:
        raise KnowledgeError("invalid_request", f"k 1..{MAX_K} olmalı")
    return KnowledgeQuery(team_ref=team_ref, locale=(locale or "").split("-")[0].lower() or None,
                          vector=[float(x) for x in emb["vector"]], limit=k)


def search(tx: ManagedTransaction, q: KnowledgeQuery, s: Settings) -> list[dict]:
    rows = tx.run("""
        MATCH (d:KbDocument)-[:HAS_CHUNK]->(c:KbChunk:Recallable)
        WHERE d.teamRef IN $teams AND d.approvedBy IS NOT NULL AND d.validFrom <= datetime()
          AND c.embeddingModel = $model
        WITH d, c, vector.similarity.cosine(c.embedding, $vector) AS cos
        WITH d, c, cos + CASE WHEN $locale IS NOT NULL AND toLower(split(c.locale, '-')[0]) = $locale
                              THEN $bonus ELSE 0.0 END AS score
        ORDER BY score DESC, c.id LIMIT $k
        RETURN c.id AS chunkId, d.id AS documentId, c.text AS text, d.title AS title,
               d.sourceUrl AS sourceUrl, c.locale AS locale, score""",
        teams=sorted({q.team_ref, APP_TEAM}), model=s.embedding_model, vector=q.vector,
        locale=q.locale, bonus=SAME_LOCALE, k=q.limit)
    return [dict(r) for r in rows]
