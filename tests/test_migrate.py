"""Migrasyon: uygulanmış hâl tekrar çalıştırmada değişmez; uygulanmış dosya değişirse durur."""

from __future__ import annotations

import pytest

from brain import migrate as mig


def test_rerun_is_noop(session, settings):
    assert mig.migrate(session, settings) == []
    assert mig.schema_version(session) == max(m.version for m in mig.load_migrations(settings))


def test_schema_objects_exist(session, settings):
    names = {r["name"] for r in session.run("SHOW CONSTRAINTS YIELD name")} | \
            {r["name"] for r in session.run("SHOW INDEXES YIELD name")}
    assert {"fan_id", "fan_event_id", "tombstone_key", "personal_user", "kb_chunk_embedding"} <= names


def test_vector_index_uses_configured_dimension(session, settings):
    row = session.run("SHOW VECTOR INDEXES YIELD name, options WHERE name = 'kb_chunk_embedding' "
                      "RETURN options.indexConfig['vector.dimensions'] AS dim").single()
    assert row["dim"] == settings.embedding_dim


def test_changed_applied_migration_is_refused(session, settings, tmp_path, monkeypatch):
    for path in mig.MIGRATIONS_DIR.glob("*.cypher"):
        (tmp_path / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    first = sorted(tmp_path.glob("001_*.cypher"))[0]
    first.write_text(first.read_text(encoding="utf-8") + "\n// sonradan eklenen satır\n", encoding="utf-8")
    monkeypatch.setattr(mig, "MIGRATIONS_DIR", tmp_path)
    with pytest.raises(mig.MigrationError):
        mig.migrate(session, settings)


def test_crlf_does_not_change_checksum(settings, tmp_path, monkeypatch):
    for path in mig.MIGRATIONS_DIR.glob("*.cypher"):
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\n", "\r\n")
        (tmp_path / path.name).write_bytes(text.encode("utf-8"))
    original = [m.checksum for m in mig.load_migrations(settings)]
    monkeypatch.setattr(mig, "MIGRATIONS_DIR", tmp_path)
    assert [m.checksum for m in mig.load_migrations(settings)] == original
