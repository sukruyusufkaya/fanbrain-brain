// Okuma yolu indeksleri. recall() taraftar başına tam kNN yapar: aday kümesi userId ile daralır (sözleşme 01 §6).
CREATE INDEX personal_user IF NOT EXISTS FOR (n:Personal) ON (n.userId);
CREATE INDEX recallable_user IF NOT EXISTS FOR (n:Recallable) ON (n.userId);
CREATE INDEX fan_event_user_created IF NOT EXISTS FOR (n:FanEvent) ON (n.userId, n.createdAt);
CREATE INDEX fan_event_match IF NOT EXISTS FOR (n:FanEvent) ON (n.matchId);
CREATE INDEX match_memory_user IF NOT EXISTS FOR (n:MatchMemory) ON (n.userId, n.matchId);
CREATE INDEX match_event_match IF NOT EXISTS FOR (n:MatchEvent) ON (n.matchId);
CREATE INDEX match_kickoff IF NOT EXISTS FOR (n:Match) ON (n.kickoffAt);
CREATE INDEX kb_chunk_team IF NOT EXISTS FOR (n:KbChunk) ON (n.teamRef);
