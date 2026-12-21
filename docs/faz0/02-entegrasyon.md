# FanBrain Beyni — Entegrasyon Noktaları (Faz 0, sürüm 0.1)

Bu belge Backend, Web ve Mobil'de beyin için nelerin değişeceğini ve hangi fazda değişeceğini listeler.
Kod satırları 2026-12-21'de `OmniBrainTech/Fanbrain-Backend` `70e1062` üzerinde bulundu.

## 1. Topoloji

```
Mobil / Web / WhatsApp ─→ Backend (NestJS) ─┬─→ Postgres (asıl kayıt: fan_events, event_enrichments, …)
                                             ├─→ AiGateway ─→ model sağlayıcı (embed, small, vision, transcribe)
                                             └─→ Beyin (FastAPI :8390) ─→ Neo4j 2025.x Community (:7687)
```

- Beyin ve Neo4j, Backend'le aynı Docker ağında; dışarıya port açılmaz.
- Backend → beyin: `BRAIN_URL`, `BRAIN_SERVICE_TOKEN` (≥ 32 karakter), `BRAIN_MODE` (`off | shadow | on`),
  `BRAIN_TIMEOUT_MS` (okuma için 800 ms önerisi).
- Beyin düşerse özellik sessizce düşer (belgedeki değişmez kural 5): sohbet beyinsiz bağlamla devam eder,
  olaylar giden kutusunda bekler.

## 2. Yazma yolu: giden kutusu

**Yeni tablolar (Prisma, additive; migration'da tablo adı `@@map` ile karşılaştırılır — P3009 tuzağı):**

| Tablo | Amaç |
|---|---|
| `fan_events` | Belgedeki tek olay dizini: id, user_id, team_ref, match_id?, minute?, kind, ref_table, ref_id, visibility, created_at. `user_id` FK `onDelete: Cascade`. |
| `brain_outbox` | id (uuid = olayın `eventId`'si), seq (bigserial, sıra), type, payload (jsonb), version, status (`PENDING/SENT/DEAD`), attempts, last_error, created_at, sent_at. |

**Yazıcı:** `src/ai/fan-memory/fan-event.writer.ts` (yeni). Kaynak satır yazıldığı **aynı Prisma işleminde**
`fan_events` satırını ve `brain_outbox` satırını yazar. Böylece kayıt kaybolmaz, sıra korunur.

**Gönderici:** `src/ai/fan-memory/brain-outbox.job.ts` (yeni), mevcut iş kuyruğunda (`src/jobs/scheduler.service.ts`)
birkaç saniyede bir: `seq` sırasıyla en çok 200 olayı `POST /v1/events`'e yollar. 422'de `failedAt`'e kadar
olanlar `SENT`, başarısız olan `attempts + 1`; 10 denemede `DEAD` ve operatör paneline uyarı.

## 3. Kaynak tablolar → `fan_events.kind` (Faz 1)

| Kaynak | Yazma noktası (bugün) | kind | attrs (kişisel metin yok) |
|---|---|---|---|
| `posts` | `feed/feed.service.ts:753` create, `:858` delete | `post` | postKind (TEXT/PHOTO/ROAR/…), hasMedia |
| `roars` | `roar/roar.service.ts:210` create, `:291` delete | `roar` | minute, scoreHome, scoreAway |
| `match_reactions` | `reactions/reactions.service.ts:119` | `reaction` | emoji; `matchEventId` = `event_id` |
| `predictions` | `match/match.service.ts:513` upsert, `:633` settle | `prediction` | homeScore, awayScore, correct, points |
| `poll_votes` | `polls/polls.service.ts:314` upsert | `vote` | option, points; matchId `polls.match_id`'den |
| `watch_plans` | `attendance/attendance.service.ts:128` upsert | `watch` | mode (HOME/STADIUM/AWAY) |
| `attendance_claims` | attendance servisi (create/upsert) | `attendance` | mode, grade |
| `chat_messages` | `chat/chat.service.ts:434`, `:511`; WhatsApp `whatsapp-gate.service.ts:362` | `chat` | role — **yalnız `chatMemory` rızasıyla** (D1) |
| `direct_messages` | — | — | **hiç girmez** (W6) |

`admin/dev-tools.service.ts` ve `dev-mock.service.ts` demo yazımları da aynı yazıcıdan geçer ya da demo
taraftarlar beyne hiç gönderilmez (Faz 1'de karar: demo kullanıcısı `isBot` ise gönderilmez).

**`team_ref` türetme** (yalnız `posts` kendi `team_ref`'ini taşıyor): `matches.team_refs ∩ users.team_ref` →
yoksa `users.team_ref` → yoksa `TeamDirectory.configOrDefault(null).key` (varsayılan kulüp). Kural koda kulüp adı
yazmaz (belgedeki değişmez kural 3).

**Geri doldurma:** `scripts/brain-backfill.ts` (yeni) kaynak tablolardan `fan_events`'i üretir, ardından
bütün taraftar, takım, maç ve maç olaylarını `*.upserted` olarak giden kutusuna yazar. Yeniden çalıştırmak
güvenlidir (`fan_events` için `(ref_table, ref_id)` tekil).

## 4. Ortak veri (Faz 1)

| Olay | Kaynak | Tetik |
|---|---|---|
| `fan.upserted` | `users` (yalnız id, team_ref, dil, memory_ai, chat rızası) | kayıt, takım değişikliği |
| `team.upserted` | `teams` | `admin/team-setup.service.ts` |
| `player.upserted` | `team_players` | kadro eşitleme |
| `match.upserted`, `match_event.upserted` | `matches`, `match_events` | `live/match-sync.service.ts` |

## 5. Rıza ve silme

| Olay | Backend'deki yer | Beyindeki sonuç |
|---|---|---|
| `memory_ai` değişti | `memories/memory-tagging.service.ts:123` (bugün tek yazma yeri) | `consent.changed`; kapanırsa zenginleştirme ve vektör silinir (W3) |
| Sohbet rızası (D1, yeni alan) | ayarlar ekranı | `consent.changed`; kapanırsa `chat` olayları silinir |
| "Bunu unut" (taraftar bilgisi) | `fan-facts/fan-facts.service.ts:107`, `:114` | `fan_fact.deleted` ve senkron `POST /v1/fans/{id}/forget` |
| Kayıt silme (gönderi, kükreme) | `feed.service.ts:858`, `roar.service.ts:291` | `fan_event.deleted` |
| Hesap silme `DELETE /me` | `account/account.service.ts:35` | `DELETE /v1/fans/{id}`; başarısızsa `fan.deleted` olayı giden kutusunda |

`users.memory_ai` boş (`null`, hiç sorulmamış) **kapalı** sayılır.

## 6. Okuma yolu (Faz 3–5)

- `src/ai/fan-memory/fan-memory.service.ts`: belgedeki `recall(q)` ve `forget(...)`. Sorgu metnini AiGateway
  `embed()` ile vektöre çevirir, `POST /v1/recall`'u çağırır, ilk 20 adayı small tier ile yeniden sıralar.
  `userId` her zaman oturumdan; araçlardan (`src/tools/`) gelen istekte de `ToolExecutor`'ın oturum kimliği.
- `src/ai/knowledge/knowledge.service.ts`: `search({ teamRef, query, k })` → `POST /v1/knowledge/search`.
- `src/ai/context/context-builder.ts` (Faz 4): anı ve bilgi dilimlerini bu iki servisten alır; bugünkü
  `conversation-context.ts` yerini alır.
- `fanbrain_memories` aracı (bugün düz liste) Faz 3'te `recall()` ile anlam araması yapar.

## 7. AiGateway eklemeleri (Faz 3)

- `ai-features.ts`: yeni grup `embed`, yeni tier `embed`; özellik anahtarları `memory_embed`, `knowledge_embed`
  (`onFailure: 'skip'` — vektörsüz kayıt yine yazılır, sonra tamamlanır).
- `ai-gateway.service.ts`: `embed(feature, texts[])`; sağlayıcıda OpenAI uyumlu `/embeddings`, `dimensions: 1024`.
- Her çağrı `ai_usage`'a yazılır. Model değişince beyin eski vektörleri reddeder; Backend yeniden üretir.

## 8. İstemciler (Faz 7)

| Ekran | Mobil (`src/app`) | Web (`src/app`) |
|---|---|---|
| Asistanın hatırladıkları (`fan_facts`) | `asistan-hafizasi` var | yok — eklenecek |
| Profil (görme, düzeltme) | yok — eklenecek | yok — eklenecek |
| Sohbet rızası anahtarı | ayarlar | ayarlar |
| "Unut" | sohbette ve hafıza ekranında | aynı |

## 9. Faz 1 kabul ölçütleri

1. Bir gönderi, kükreme, tepki, tahmin, oy, izleme planı ve stat bildirimi `fan_events` ile `brain_outbox`'a aynı
   işlemde yazılır (birim testleri).
2. Gönderici olayları sırayla yollar; beyin kapalıyken bekler, açılınca kaldığı yerden devam eder.
3. Beyinde aynı olay iki kez uygulanınca graf değişmez; eski sürüm yok sayılır.
4. Hesap silme ve kayıt silme beyinde iz bırakmaz (değişmez denetimi + test).
5. Geri doldurma yerel Postgres kopyasında iki kez çalışır, ikinci çalıştırma 0 yeni satır üretir.
