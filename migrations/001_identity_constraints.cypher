// Kimlik kısıtları (sözleşme 01 §3). Kimlikler Postgres kimlikleridir.
// Community'de alan zorunluluğu kısıtı yok; zorunlu alanları invariants.py denetler.
CREATE CONSTRAINT fan_id IF NOT EXISTS FOR (n:Fan) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT team_ref IF NOT EXISTS FOR (n:Team) REQUIRE n.teamRef IS UNIQUE;
CREATE CONSTRAINT player_ref IF NOT EXISTS FOR (n:Player) REQUIRE n.playerRef IS UNIQUE;
CREATE CONSTRAINT match_id IF NOT EXISTS FOR (n:Match) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT match_event_id IF NOT EXISTS FOR (n:MatchEvent) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT fan_event_id IF NOT EXISTS FOR (n:FanEvent) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT fan_fact_id IF NOT EXISTS FOR (n:FanFact) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT match_memory_id IF NOT EXISTS FOR (n:MatchMemory) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT fan_profile_id IF NOT EXISTS FOR (n:FanProfile) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT kb_document_id IF NOT EXISTS FOR (n:KbDocument) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT kb_chunk_id IF NOT EXISTS FOR (n:KbChunk) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT tombstone_key IF NOT EXISTS FOR (n:Tombstone) REQUIRE n.key IS UNIQUE;
CREATE CONSTRAINT schema_migration_version IF NOT EXISTS FOR (n:SchemaMigration) REQUIRE n.version IS UNIQUE;
