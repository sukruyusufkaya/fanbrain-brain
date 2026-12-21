"""Sürümlü Cypher migrasyon çalıştırıcı.

Kullanım:
    python -m brain.migrate            # bekleyenleri uygula
    python -m brain.migrate --status   # durum ve sunucu raporu

Her dosya `migrations/NNN_ad.cypher`; ifadeler `;` ile biter, `//` satırları yorumdur. Uygulanan sürüm
(:SchemaMigration {version, name, checksum, appliedAt}) olarak kaydedilir. Bütün ifadeler IF NOT EXISTS
olduğundan yeniden çalıştırmak güvenlidir; uygulandıktan sonra içeriği değişen dosya hata verir
(sessiz şema kayması olmasın: model ya da boyut değişirse yeni migrasyon yazılır).
"""

from __future__ import annotations

import argparse
import hashlib
from dataclasses import dataclass

from neo4j import Session

from .config import ROOT, Settings, load_settings
from .db import detect, make_driver

MIGRATIONS_DIR = ROOT / "migrations"


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]
    checksum: str


def _render(text: str, s: Settings) -> str:
    return text.replace("{{EMBEDDING_DIM}}", str(s.embedding_dim))


def load_migrations(s: Settings) -> list[Migration]:
    out: list[Migration] = []
    for path in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.cypher")):
        # Satır sonunu normalleştir: Windows'ta git autocrlf sağlama toplamını değiştirmesin.
        rendered = _render(path.read_text(encoding="utf-8").replace("\r\n", "\n"), s)
        body = "\n".join(line for line in rendered.splitlines() if not line.strip().startswith("//"))
        statements = tuple(st.strip() for st in body.split(";") if st.strip())
        out.append(Migration(version=int(path.name[:3]), name=path.stem[4:], statements=statements,
                             checksum=hashlib.sha256(rendered.encode("utf-8")).hexdigest()))
    versions = [m.version for m in out]
    if len(versions) != len(set(versions)):
        raise MigrationError("Aynı sürüm numaralı iki migrasyon var")
    return out


def applied(session: Session) -> dict[int, str]:
    rows = session.run("MATCH (m:SchemaMigration) RETURN m.version AS v, m.checksum AS c")
    return {r["v"]: r["c"] for r in rows}


def schema_version(session: Session) -> int:
    row = session.run("MATCH (m:SchemaMigration) RETURN max(m.version) AS v").single()
    return row["v"] or 0


def migrate(session: Session, s: Settings) -> list[str]:
    done = applied(session)
    log: list[str] = []
    for m in load_migrations(s):
        if m.version in done:
            if done[m.version] != m.checksum:
                raise MigrationError(f"{m.version:03d}_{m.name} uygulandıktan sonra değişmiş; yeni migrasyon ekleyin")
            continue
        for statement in m.statements:
            session.run(statement).consume()
        session.run("MERGE (x:SchemaMigration {version: $v}) "
                    "SET x.name = $n, x.checksum = $c, x.appliedAt = coalesce(x.appliedAt, datetime())",
                    v=m.version, n=m.name, c=m.checksum).consume()
        log.append(f"uygulandı {m.version:03d}_{m.name} ({len(m.statements)} ifade)")
    session.run("CALL db.awaitIndexes(300)").consume()
    return log


def status(session: Session, s: Settings) -> list[str]:
    caps = detect(session)
    done = applied(session)
    out = [f"sunucu: Neo4j {caps.version} {caps.edition} — alan kısıtları: "
           f"{'veritabanında' if caps.property_constraints else 'uygulama tarafında'}, vektör: "
           f"{'filtreli SEARCH' if caps.filtered_vector_search else 'ön filtre + tam kNN'}"]
    for m in load_migrations(s):
        out.append(f"{m.version:03d}_{m.name}: {'uygulandı' if m.version in done else 'bekliyor'}")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()
    s = load_settings()
    with make_driver(s) as driver, driver.session(database=s.neo4j_database) as session:
        log = status(session, s) if args.status else (migrate(session, s) or ["Bekleyen migrasyon yok"])
        print("\n".join(log))


if __name__ == "__main__":
    main()
