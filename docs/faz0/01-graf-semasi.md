# FanBrain Beyni — Graf Şeması ve Değişmezler (Faz 0, sürüm 0.1)

Kaynak: `FanBrain AI Şeması.pdf`, pano 2 (Taraftar Belleği), pano 3 (Bilgi ve Bağlam), pano 6 (Güvenlik).
Kararlar (2026-12-21): ayrı beyin servisi; **Postgres asıl kayıt, Neo4j türetilmiş**; vektörü Backend'deki
AiGateway üretir; beyin hiçbir modeli çağırmaz.

## 1. İlkeler

- **K1 Türetilmiş katman.** Neo4j'deki her düğüm Postgres'teki bir satırdan gelir ve oradan yeniden kurulabilir.
  Neo4j silinirse geri doldurma (`fan_events` + kaynak tablolar) aynı grafı üretir.
- **K2 Modelsiz beyin.** Beyin metin üretmez, sınıflandırmaz, embedding hesaplamaz. Vektörü olaylarla ve sorgu
  isteğiyle Backend getirir. Böylece maliyet `ai_usage`'a yazılır, model konsoldan değişir.
- **K3 Kimlik oturumdan.** `userId` ve `teamRef` her istekte Backend'in oturumundan gelir; model veremez.
- **K4 Kod sayar.** Skor, dakika, puan, tarih yapısal alanlardır; beyin bunları metinden çıkarmaz.
- **K5 Kimlikler Postgres kimlikleridir.** Düğüm `id`'si kaynak satırın uuid'sidir; ayrı kimlik üretilmez
  (istisna: `MatchMemory.id = "<userId>:<matchId>"`).

## 2. Sunucu: Neo4j 2025.12 Community (yerelde doğrulandı, 2026-12-21)

| Yetenek | Durum | Sonuç |
|---|---|---|
| Tekil kısıt (`IS UNIQUE`) | var | kimlik kısıtları veritabanında |
| Alan zorunluluğu (`IS NOT NULL`), tür kısıtı | **yok** (Enterprise) | `invariants.py` uygulama tarafında denetler |
| Düz vektör indeksi + `db.index.vector.queryNodes` | var | bilgi parçalarında yaklaşık arama |
| Filtreli vektör indeksi (`WITH [...]`), `SEARCH` | **yok** (Enterprise) | kişisel bellekte ön filtre + tam kNN |
| `vector.similarity.cosine()` | var | tam kNN skoru (ham cosine) |

`db.index.vector.queryNodes` skoru `(1 + cos) / 2`'dir; API her yerde **ham cosine** döndürür.

## 3. Düğümler

Zorunlu alanlar **kalın**. Kişisel düğümler (`:Personal`) `userId` ve `teamRef` taşır.
Anlam aramasına giren düğümler ayrıca `:Recallable` etiketi ve `embedding`, `embeddingModel` taşır.

| Etiket | Kaynak (Postgres) | Alanlar |
|---|---|---|
| `Fan` | `users` | **id**, **teamRef**, locale, **memoryAi** (bool), **chatMemory** (bool), syncVersion |
| `Team` | `teams` | **teamRef**, shortName, countryCode |
| `Player` | `team_players` + sağlayıcı | **playerRef**, name |
| `Match` | `matches` | **id**, **kickoffAt**, **status**, homeTeamRef, awayTeamRef, **teamRefs**[], homeScore, awayScore, finishedAt, syncVersion |
| `MatchEvent` | `match_events` | **id**, **matchId**, **minute**, extraMinute, **kind**, side, teamRef, playerRef, assistRef |
| `FanEvent:Personal` | `fan_events` (+ `event_enrichments`) | **id**, **userId**, **teamRef**, **kind**, **refTable**, **refId**, matchId, minute, **visibility**, **createdAt**, attrs (JSON metin); zenginleştirme: text, lang, emotionLabel, emotionIntensity, caption, safety, enrichModel, enrichVersion |
| `FanFact:Personal` | `fan_facts` | **id**, **userId**, **teamRef**, **text**, **kind**, **source** (said/confirmed), lastUsedAt, expiresAt |
| `MatchMemory:Personal` | `match_memories` | **id**, **userId**, **teamRef**, **matchId**, **summary**, emotionCurve (JSON metin), watchedAt, predictionHit, **builtAt** |
| `FanProfile:Personal` | `fan_profiles` | **id** (= userId:teamRef), **userId**, **teamRef**, traits (JSON metin), evidence (JSON metin), **rebuiltAt** |
| `KbDocument` | `kb_documents` | **id**, **teamRef**, **locale**, **kind**, title, sourceUrl, **approvedBy**, **validFrom** |
| `KbChunk:Recallable` | `kb_chunks` | **id**, **documentId**, **teamRef**, **locale**, **ord**, **text**, embedding, embeddingModel |
| `Tombstone` | — | **key** (ownerType:ownerId ya da fan:\<hash\>), **at** — kişisel içerik taşımaz |
| `SchemaMigration` | — | version, name, checksum, appliedAt, skipped |

`FanEvent.kind`: `post | roar | reaction | prediction | vote | attendance | watch | chat | feedback`
(belgedeki liste + `chat`; `chat` yalnız `chatMemory` rızasıyla, bkz. I5).

`FanFact.kind`: `favourite | ritual | story | preference`.

## 4. İlişkiler

| İlişki | Anlamı |
|---|---|
| `(Fan)-[:SUPPORTS]->(Team)` | taraftarın takımı (`users.team_ref`) |
| `(Player)-[:PLAYS_FOR]->(Team)` | kadro |
| `(Match)-[:HOME]->(Team)`, `(Match)-[:AWAY]->(Team)` | ev ve deplasman |
| `(MatchEvent)-[:IN]->(Match)`, `(MatchEvent)-[:BY]->(Player)` | canlı olay |
| `(Fan)-[:DID]->(FanEvent)` | olayın sahibi (tek) |
| `(FanEvent)-[:DURING]->(Match)` | olay bir maç sırasında |
| `(FanEvent)-[:REACTS_TO]->(MatchEvent)` | tepki bir canlı olaya (`match_reactions.event_id`) |
| `(FanEvent)-[:MENTIONS]->(Player\|Team\|Match)` | zenginleştirmenin bulduğu varlıklar |
| `(Fan)-[:HAS_FACT]->(FanFact)`, `(FanFact)-[:ABOUT]->(Player\|Team\|Match)` | taraftarın söylediği |
| `(Fan)-[:REMEMBERS]->(MatchMemory)-[:OF]->(Match)` | bir taraftarın bir maçı |
| `(MatchMemory)-[:HIGHLIGHT]->(FanEvent)` | özetin dayandığı anlar |
| `(Fan)-[:HAS_PROFILE]->(FanProfile)` | kalıcı profil |
| `(Fan)-[:FAVOURS {score, evidence, lastAt}]->(Player)` | profildeki favori oyuncular |
| `(KbDocument)-[:HAS_CHUNK]->(KbChunk)`, `(KbDocument)-[:ABOUT]->(Team\|Player\|Match)` | onaylı kulüp bilgisi |

Kişisel düğümler arasında **taraftarlar arası ilişki yoktur**: bir taraftarın düğümünden başka bir taraftarın
kişisel düğümüne yol kurulamaz. Ortak düğümler (Team, Player, Match, MatchEvent, Kb*) yalnız kamusal veridir.

## 5. Değişmezler

`invariants.py` her birini bir Cypher sorgusuyla denetler (ihlal sayısı 0 olmalı). Community'de alan
zorunluluğu kısıtı olmadığından §3'teki kalın alanlar da aynı yoldan denetlenir.

| No | Kural | Belgedeki dayanak |
|---|---|---|
| I1 | Her `:Personal` düğüm tam bir sahip ilişkisiyle, aynı `id`'li bir `Fan`'a bağlıdır. | pano 2 sert filtre |
| I2 | Her `:Personal` ve `KbChunk` düğümünde `teamRef` doludur (boşsa Backend varsayılan kulübü yazar). | değişmez kural 3 |
| I3 | `memoryAi = false` olan taraftarın hiçbir düğümünde zenginleştirme alanı ya da `embedding` yoktur. | pano 2 izin |
| I4 | `chatMemory = false` olan taraftarın `kind = 'chat'` olayı yoktur. | pano 2, değişmez kural 6 |
| I5 | Hiçbir kişisel düğüm iki farklı taraftarın düğümüne bağlanmaz. | pano 6 gizlilik |
| I6 | Bütün `:Recallable` düğümlerin `embeddingModel`'i yapılandırılmış modeldir; boyut sabittir. | tek model |
| I7 | `Tombstone` düğümü kişisel metin taşımaz; anahtarı olan nesne grafta yeniden var olamaz. | unutma |
| I8 | `MatchEvent`, `DURING`, `HIGHLIGHT` hedefleri var olan düğümlerdir (sarkan kimlik yok). | bütünlük |
| I9 | `KbDocument.approvedBy` doludur; onaysız içerik parçalanmaz. | pano 3 |
| I10 | `FanFact.source` `said` ya da `confirmed`; davranıştan çıkan bilgi `FanFact` olamaz. | pano 2 |

Ek kurallar (yazma yolunda, değişmez sorgusu değil):

- **W1 Hassas kategori.** Sağlık, din, siyaset, cinsel yönelim, mali durum hiçbir katmana yazılmaz. Sınıflandırmayı
  Backend'in algı adımı yapar; olayda `sensitive: true` gelirse beyin içeriği yazmaz, yalnız işaretçiyi tutar.
- **W2 Sıra ve tekrar.** Her olayda `eventId` ve varlık başına `version` vardır. Aynı ya da eski sürüm yok sayılır.
- **W3 Rıza geri alınınca** (`consent.changed`, `memoryAi: false`) o taraftarın bütün zenginleştirme alanları ve
  vektörleri aynı işlemde silinir.
- **W4 Unutma.** `forget(userId, ownerType, ownerId)` düğümü, vektörünü, ilişkilerini ve profildeki izini siler,
  `Tombstone` yazar. Profil yeniden hesabı Backend'in işidir (Faz 6).
- **W5 Hesap silme.** `fan.deleted` taraftarın bütün kişisel düğümlerini ve `Fan` düğümünü siler; tombstone anahtarı
  kimliğin tuzlu özetidir.
- **W6 Özel mesaj.** `direct_messages` hiçbir olaya dönüşmez.

## 6. Okuma yolu: `recall()`

Belgedeki `RecallQuery` / `RecallItem` arayüzü korunur (sözleşme: `contracts/brain-api.yaml`).

1. **Sert filtre:** `userId` + izin. `team_ref` eşleşmesi aranır; başka taraftarın düğümü asla aday olmaz.
   `visibility = 'private'` olay yalnız sahibinin bağlamına girer (sahibi zaten `userId`).
2. **Aday:** taraftarın `:Recallable` düğümleri üzerinde tam kNN (`vector.similarity.cosine`). Taraftar başına
   düğüm sayısı az olduğu için indeks gerekmez; `(:Personal {userId})` aralık indeksi yeter.
3. **Hibrit skor** (başlangıç ağırlıkları, Faz 3'te ölçümle ayarlanır):
   `skor = 0,70 · ilgi + 0,15 · e^(−gün/180) · ilgi + 0,15 · varlık`; varlık = aynı maç 1, aynı oyuncu 0,5.
   `ilgi = 1 − (en_iyi_cos − cos) / max(en_iyi_cos − en_kötü_cos, 0,05)`, taraftarın anı havuzu üzerinde.
   Neden: gerçek embedding'lerde ilgili ile ilgisiz anının cosine farkı küçük (≈0,05); ham cosine'e
   eklenen yenilik, yeni ama ilgisiz anıyı eski ve doğru anının önüne geçiriyordu (2026-12-31 düzeltmesi).
   Yenilik ilgiyle çarpılır: ilgili anılar arasında yeniyi öne alır, ilgisiz anıyı yukarı taşımaz.
4. **Yeniden sıralama** Backend'de, small tier ile, ilk 20 aday üzerinde. Beyin `candidates` kadar aday döndürür.
5. **Rızasız taraftar** (`memoryAi = false`): vektör yok; aday yalnız zaman ve varlık sinyaliyle sıralanır.

Bilgi araması (`search()`): `KbChunk` düz vektör indeksi üzerinde `queryNodes` ile `teamRef` başına yeterli aday
alınıp `teamRef` ile süzülür; bir kulüpte parça sayısı azsa tam kNN'e düşülür. `locale` sert filtre değil,
sıralama sinyalidir.

## 7. Embedding

- Model ve boyut beynin yapılandırmasındadır (`EMBEDDING_MODEL`, `EMBEDDING_DIM`; varsayılan
  `text-embedding-3-small`, 1024). Backend aynı değerle üretir; uyuşmayan vektör reddedilir (I6).
- Model değişirse eski vektörler silinir, Backend yeniden üretir (`memory_embeddings.model` belgedeki kural).

## 8. Açık kararlar

| No | Konu | Öneri |
|---|---|---|
| D1 | Sohbet rızası alanının adı | `users.chat_memory` (mevcut `users.memory_ai` ile karışmasın); ürün kararı |
| D2 | Canlı sunucu ve ağ | beyin + Neo4j aynı sunucuda Backend'le bir Docker ağında; sunucu bilgisi bekleniyor |
| D3 | Bilgi parçası sayısı büyürse | Enterprise/Aura'ya geçişte filtreli indekse göç (`migrate --rebuild-vector-indexes`) |
| D4 | Hibrit skor ağırlıkları | Faz 3'te `recall@k` ölçümüyle |
