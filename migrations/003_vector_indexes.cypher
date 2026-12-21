// Kulüp bilgisi için düz (filtresiz) vektör indeksi; Community filtreli indeksi desteklemez (sözleşme 01 §2).
// Kişisel bellek vektör indeksi kullanmaz: userId ön filtresi + vector.similarity.cosine ile tam kNN.
// Boyut EMBEDDING_DIM'den gelir; model ya da boyut değişirse yeni migrasyonla indeks yeniden kurulur.
CREATE VECTOR INDEX kb_chunk_embedding IF NOT EXISTS FOR (n:KbChunk) ON n.embedding
OPTIONS {indexConfig: {`vector.dimensions`: {{EMBEDDING_DIM}}, `vector.similarity_function`: 'cosine'}};
