"""Faz 9: bellek eval'i, recall@k.

Her soru için doğru anı bilinir; hibrit sıralama onu ilk k içine koyuyor mu?
Vektörler elle kurulur (konu başına bir eksen, komşu eksenlere biraz gürültü),
böylece ölçülen, modelin değil sıralamanın kalitesidir. Gerçek modelle ölçüm
Backend'in `dev/gen-evals/` betiğinin işi.
"""

from __future__ import annotations

from test_recall import ask, axis, embedded, world  # noqa: F401  (fixture)
from test_sync import clean

TOPICS = 8


def topic(i: int, noise: float = 0.25) -> list[float]:
    """i. konunun yönü; sonraki eksene biraz kayık, ki konular birbirine benzesin."""
    weights = [0.0] * (TOPICS + 1)
    weights[i] = 1.0
    weights[i + 1] = noise
    return axis(*weights)


def recall_at_k(cases: list[tuple[str, list[str]]], k: int) -> float:
    return sum(expected in ranked[:k] for expected, ranked in cases) / len(cases)


def test_recall_at_k_holds_on_the_golden_set(world, driver, settings, session):  # noqa: F811
    memories = []
    for i in range(TOPICS):
        event_id, _ = world.event()
        embedded(world, event_id, topic(i), text=f"Anı {i}")
        memories.append(event_id)

    # Soru, anının kendisi değil: aynı konu, öbür yana kayık.
    cases = []
    for i, expected in enumerate(memories):
        weights = [0.0] * (TOPICS + 1)
        weights[i] = 1.0
        if i > 0:
            weights[i - 1] = 0.2
        items = ask(world, driver, settings, axis(*weights))
        cases.append((expected, [item["ownerId"] for item in items]))

    at1, at3 = recall_at_k(cases, 1), recall_at_k(cases, 3)
    print(f"recall@1={at1:.3f} recall@3={at3:.3f} over {len(cases)} queries")
    assert at3 == 1.0
    assert at1 >= 0.75
    clean(session, settings)
