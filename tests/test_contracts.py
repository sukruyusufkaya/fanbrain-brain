"""Olay sözleşmesi: her tür için geçerli örnek geçer, kural dışı olaylar reddedilir."""

from __future__ import annotations

import copy
import json

import pytest

from brain.validation import SCHEMA_PATH, InvalidEvent, validate_event

from samples import PAYLOADS, emb, envelope


def test_every_event_type_has_a_sample():
    declared = set(json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))["properties"]["type"]["enum"])
    assert declared == set(PAYLOADS)


@pytest.mark.parametrize("type_", sorted(PAYLOADS))
def test_valid_samples_pass(type_, settings):
    validate_event(envelope(type_, copy.deepcopy(PAYLOADS[type_])), settings)


def _reject(event, settings, code="invalid_event"):
    with pytest.raises(InvalidEvent) as info:
        validate_event(event, settings)
    assert info.value.code == code
    return info.value.detail


@pytest.mark.parametrize("type_, mutate", [
    ("fan.upserted", lambda p: p.update(phone="+905551112233")),          # kimlik bilgisi gönderilmez
    ("fan.upserted", lambda p: p.pop("teamRef")),                          # I2: teamRef zorunlu
    ("fan_event.upserted", lambda p: p.update(kind="dm")),                 # W6: özel mesaj olay değildir
    ("fan_event.upserted", lambda p: p.update(visibility="friends")),
    ("fan_event.upserted", lambda p: p["attrs"].update(note={"text": "x"})),  # attrs yalnız düz değer
    ("fan_event.upserted", lambda p: p.update(createdAt="dün akşam")),     # tarih biçimi
    ("fan_fact.upserted", lambda p: p.update(source="inferred")),          # I10: davranış FanFact olamaz
    ("kb_document.upserted", lambda p: p.pop("approvedBy")),               # I9: onaysız içerik yok
    ("kb_document.upserted", lambda p: p.update(chunks=[])),
    ("fan_event.enriched", lambda p: p["emotion"].update(intensity=1.5)),
])
def test_rule_breaking_payloads_are_rejected(type_, mutate, settings):
    payload = copy.deepcopy(PAYLOADS[type_])
    mutate(payload)
    _reject(envelope(type_, payload), settings)


def test_unknown_type_and_missing_envelope_fields(settings):
    _reject(envelope("fan.hacked", {}), settings)
    event = envelope("fan.deleted", copy.deepcopy(PAYLOADS["fan.deleted"]))
    del event["version"]
    _reject(event, settings)


@pytest.mark.parametrize("vector", [emb(dim=512), emb(model="other-model")])
def test_embedding_must_match_configured_model(vector, settings):
    payload = copy.deepcopy(PAYLOADS["fan_fact.upserted"])
    payload["embedding"] = vector
    _reject(envelope("fan_fact.upserted", payload), settings, code="embedding_mismatch")


def test_nested_chunk_embedding_is_checked(settings):
    payload = copy.deepcopy(PAYLOADS["kb_document.upserted"])
    payload["chunks"][0]["embedding"] = emb(dim=16)
    _reject(envelope("kb_document.upserted", payload), settings, code="embedding_mismatch")
