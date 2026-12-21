"""Senkron olaylarını `contracts/sync-events.schema.json` ile doğrular (W2, I6 ön koşulu)."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any, Iterator

from jsonschema import Draft202012Validator, FormatChecker

from .config import ROOT, Settings

SCHEMA_PATH = ROOT / "contracts" / "sync-events.schema.json"


class InvalidEvent(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _embeddings(value: Any) -> Iterator[dict]:
    """Olayın içindeki bütün `embedding` nesneleri (kök, parça listesi dahil)."""
    if isinstance(value, dict):
        for key, inner in value.items():
            if key == "embedding" and isinstance(inner, dict):
                yield inner
            else:
                yield from _embeddings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _embeddings(inner)


def validate_event(event: Any, s: Settings) -> None:
    errors = sorted(_validator().iter_errors(event), key=lambda e: list(e.absolute_path))
    if errors:
        first = errors[0]
        where = "/".join(str(p) for p in first.absolute_path) or "(kök)"
        raise InvalidEvent("invalid_event", f"{where}: {first.message}")
    for emb in _embeddings(event.get("payload", {})):
        if emb["model"] != s.embedding_model or len(emb["vector"]) != s.embedding_dim:
            raise InvalidEvent("embedding_mismatch",
                               f"beklenen {s.embedding_model}@{s.embedding_dim}, "
                               f"gelen {emb['model']}@{len(emb['vector'])}")
