"""Neo4j sürücü fabrikası ve sunucu yetenekleri."""

from __future__ import annotations

from dataclasses import dataclass

from neo4j import Driver, GraphDatabase, Session

from .config import Settings


def make_driver(s: Settings) -> Driver:
    # Sunucu bildirimleri (ör. "etiket henüz yok") çıktıyı boğmasın; hatalar yine istisna olarak gelir.
    driver = GraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_username, s.neo4j_password),
                                  notifications_min_severity="OFF")
    driver.verify_connectivity()
    return driver


@dataclass(frozen=True)
class Capabilities:
    """Sunucunun neyi desteklediği (sözleşme 01 §2)."""
    version: str
    edition: str

    @property
    def enterprise(self) -> bool:
        return self.edition.lower() != "community"

    @property
    def property_constraints(self) -> bool:
        """Alan zorunluluğu ve tür kısıtı yalnız Enterprise/Aura'da."""
        return self.enterprise

    @property
    def filtered_vector_search(self) -> bool:
        """Filtreli vektör indeksi ve SEARCH yalnız Enterprise 2025.x'te; Community'de tam kNN."""
        return self.enterprise and self.version[:4].isdigit() and int(self.version[:4]) >= 2025


def detect(session: Session) -> Capabilities:
    row = session.run("CALL dbms.components() YIELD name, versions, edition "
                      "WHERE name = 'Neo4j Kernel' RETURN versions[0] AS v, edition AS e").single()
    return Capabilities(version=row["v"], edition=row["e"])
