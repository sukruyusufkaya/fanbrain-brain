"""Ortam yapılandırması: .env okur, gizli değerleri asla yazdırmaz."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD")
MIN_TOKEN_LENGTH = 32
MIN_SALT_LENGTH = 16


def _load_dotenv(path: Path) -> None:
    """Basit KEY=VALUE okuyucu; ortamda zaten olan değeri ezmez."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    neo4j_uri: str
    neo4j_username: str
    neo4j_password: str
    neo4j_database: str
    service_token: str
    hash_salt: str
    embedding_model: str
    embedding_dim: int

    def __repr__(self) -> str:  # parola ve jeton log'a sızmasın
        return (f"Settings(neo4j_uri={self.neo4j_uri!r}, neo4j_database={self.neo4j_database!r}, "
                f"embedding_model={self.embedding_model!r}, embedding_dim={self.embedding_dim})")


def load_settings() -> Settings:
    _load_dotenv(ROOT / ".env")
    missing = [k for k in REQUIRED if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"Eksik ortam değişkeni: {', '.join(missing)} (.env.example'a bakın)")
    dim = int(os.environ.get("EMBEDDING_DIM", "1024"))
    if not 8 <= dim <= 4096:
        raise SystemExit("EMBEDDING_DIM 8 ile 4096 arasında olmalı")
    return Settings(
        neo4j_uri=os.environ["NEO4J_URI"],
        neo4j_username=os.environ["NEO4J_USERNAME"],
        neo4j_password=os.environ["NEO4J_PASSWORD"],
        neo4j_database=os.environ.get("NEO4J_DATABASE", "neo4j"),
        service_token=os.environ.get("BRAIN_SERVICE_TOKEN", ""),
        hash_salt=os.environ.get("BRAIN_HASH_SALT", ""),
        embedding_model=os.environ.get("EMBEDDING_MODEL", "text-embedding-3-small"),
        embedding_dim=dim,
    )
