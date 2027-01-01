from datetime import datetime, timedelta, timezone

import pytest

from mdtool import meta

NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)
OLD = "2022-01-19T06:00:00.000Z"


class Lib:
    """Card 11 is an alternate picture of card 1."""
    en = {i: f"Card {i}" for i in range(1, 10)} | {11: "Card 1"}
    canon = {i: i for i in range(1, 10)} | {11: 1}


def card(i, rarity="UR", number=None, **more):
    return {"_id": f"m{i}", "name": f"Card {i}", "konamiID": number or str(i), "rarity": rarity, "release": OLD, **more}


def deck(days_ago, **amounts):
    return {"created": (NOW - timedelta(days=days_ago)).isoformat(), "deckType": {"name": "T"}, "extra": [],
            "main": [{"card": {"_id": k}, "amount": n} for k, n in amounts.items()]}


def build(cards, decks):
    decks = decks + [deck(50) for _ in range(1000 - len(decks))]
    return meta.summarise(cards, decks, None, Lib, NOW)


def advise(m, *owned, rarity="UR", locks=()):
    rows = [{"card": c, "rarity": r, "count": n} for c, r, n in owned]
    return {(x["card"], x["reason"]): x["cut"] for x in meta.advise(rows, m, set(locks), rarity)}


def test_rates_count_decks_not_copies():
    m = build([card(1), card(2)], [deck(1, m1=3), deck(50, m1=1), deck(2)])["cards"]
    assert m[1]["rate"] == 0.2 and m[1]["recent"] == 50.0 and m[1]["max"] == 3
    assert m[2]["rate"] == 0


def test_unused_and_copies_above_three_are_split():
    m = build([card(1)], [])
    assert advise(m, (1, "UR", 5)) == {(1, "surplus"): 2, (1, "unused"): 3}


def test_used_card_keeps_what_decks_play():
    m = build([card(1), card(2)], [deck(1, m1=2, m2=3) for _ in range(100)])
    assert advise(m, (1, "UR", 3), (2, "UR", 3)) == {(1, "over"): 1}
    assert advise(m, (1, "UR", 5)) == {(1, "surplus"): 2, (1, "over"): 1}


def test_rarely_used_card_is_only_information():
    m = build([card(1)], [deck(1, m1=3)])
    assert advise(m, (1, "UR", 3)) == {(1, "rare"): 3}


def test_rarer_alternate_art_is_never_recommended():
    cards = [card(1, "SR"), card(8, "UR", number="11", alternateArt=True)]
    for order in (cards, cards[::-1]):  # the normal card must win in either order
        m = build(order, [])
        assert advise(m, (1, "UR", 2), (1, "SR", 3)) == {(1, "variant"): 2}


def test_alternate_art_use_counts_for_the_card():
    m = build([card(1), card(8, number="11", alternateArt=True)], [deck(1, m8=2)])["cards"]
    assert m[1]["rate"] == 0.1


def test_new_and_unmatched_cards_are_not_recommended():
    m = build([card(1, release="2026-12-20T00:00:00.000Z")], [])
    assert advise(m, (1, "UR", 2), (9, "UR", 1)) == {(1, "new"): 2, (9, "unknown"): 1}


def test_small_sample_is_refused():
    with pytest.raises(ValueError, match="样本太少"):
        meta.summarise([card(1)], [deck(1)], None, Lib, NOW)


def test_saved_data_reads_back(tmp_path):
    m = build([card(1)], [deck(1, m1=3)])
    meta.save(m, tmp_path / "m.json")
    assert meta.load(tmp_path / "m.json") == m


def test_dismantlable_copies_limit_the_advice():
    m = build([card(1)], [])
    owned = [{"card": 1, "rarity": "UR", "count": 8}]
    go = lambda free: [(x["reason"], x["cut"], x["can"], x["dust"], x["checked"])
                       for x in meta.advise(owned, m, set(), "UR", {(1, "UR"): free} if free else {})]
    assert go({"basic": [7, 0], "shiny": [1, 1]}) == [("surplus", 5, 1, 15, True), ("unused", 3, 0, 0, True)]
    assert go({"basic": [7, 7], "shiny": [1, 1]}) == [("surplus", 5, 5, 50, True), ("unused", 3, 3, 35, True)]
    assert go({"shiny": [1, 1]})[0] == ("surplus", 5, 1, 15, False)
    assert go(None) == [("surplus", 5, 0, 0, False), ("unused", 3, 0, 0, False)]


def test_reading_expires_when_the_collection_changes(tmp_path):
    from mdtool.store import Store
    s = Store(tmp_path / "c.db")
    s.save([{"card": 1, "rarity": "UR", "count": 8}])
    s.save_free(1, "UR", "a", "basic", 7, 0, True)
    s.save_free(1, "UR", "b", "shiny", 1, 1, False)
    assert s.free() == {(1, "UR"): {"basic": [7, 0], "shiny": [1, 1]}}
    s.save_free(1, "UR", "a", "basic", 7, 2, True)
    assert s.free() == {(1, "UR"): {"basic": [7, 2]}}
    s.set_copies(1, "UR", 1, [7, 0, 0])
    assert s.free() == {}
    s.set_free(1, "UR", 99)
    assert s.free() == {(1, "UR"): {"unknown": [7, 7]}}
