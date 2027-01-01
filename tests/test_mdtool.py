import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from mdtool import vision
from mdtool.finish import FinishReader
from mdtool.capture import load_screenshot
from mdtool.stitch import Scan
from mdtool.store import Store

HERE = Path(__file__).parent
FRAMES = sorted((HERE / "frames").glob("*.png"))


@pytest.fixture(scope="session")
def frames(library):
    if not FRAMES:
        pytest.skip("no screenshots in tests/frames")
    return [vision.read_frame(vision.normalise(load_screenshot(f)), library) for f in FRAMES]


@pytest.fixture
def counter():
    return vision.Counter(HERE.parent / "mdtool" / "models" / "digits.npz")


def test_recorded_list_is_read_exactly(frames, library, counter):
    scan = Scan()
    assert all(scan.add(f) for f in frames)
    expected = {(r, c): (library.canon[i], n) for r, c, i, n in json.loads((HERE / "expected.json").read_text())}
    results = scan.results(counter, FinishReader(HERE.parent / "mdtool" / "models" / "finish.npz"))
    assert {(t["row"], t["col"]) for t in results} >= {k for k in expected if k[0] < 12}
    for t in results:
        card, count = expected[t["row"], t["col"]]
        # Anything wrong must be flagged, and complete rows must be fully read.
        assert t["card"] == card or not t["card_ok"]
        assert t["count"] == count or not t["count_ok"]
        if t["row"] < 12:
            assert (t["card"], t["count"]) == (card, count)


def test_repeating_and_scrolling_back_adds_nothing(frames):
    a, b = Scan(), Scan()
    for f in frames:
        a.add(f)
    for f in [*frames, *reversed(frames)]:
        b.add(f)
    assert len(a.tiles()) == len(b.tiles())


def test_jump_without_overlap_is_reported(frames):
    scan = Scan()
    scan.add(frames[0][:2])
    before = len(scan.tiles())
    assert scan.add(frames[-1][-2:]) is False
    assert scan.lost and len(scan.tiles()) == before


def test_scaled_window_reads_the_same(frames, library):
    img = load_screenshot(FRAMES[0])
    big = vision.normalise(cv2.resize(img, (1920, 1080), interpolation=cv2.INTER_CUBIC))
    cards = lambda im: [[t and t.card for t in r] for r in vision.read_frame(im, library)]
    assert cards(big) == cards(img)


def test_screen_without_card_list_gives_nothing(library):
    assert vision.read_frame(np.full((720, 1280, 3), 40, np.uint8), library) == []


def test_two_digit_count_is_not_trusted(counter):
    bank = {l: i for l, i in counter.bank}
    for units in "1234567":
        img = bank[units].copy()
        img[6:21, 5:22] = int(np.median(bank[units][7:20, 5:8]))
        img[6:21, 12:20] = bank[units][6:21, 9:17]
        img[6:21, 5:12] = bank["1"][6:21, 9:16]
        assert counter.read([img])[1] is False


def test_correction_is_learned(tmp_path):
    user = tmp_path / "user.npz"
    c = vision.Counter(HERE.parent / "mdtool" / "models" / "digits.npz", user)
    img = np.random.default_rng(0).integers(0, 255, (24, 22), np.uint8)
    assert c.read([img])[1] is False
    c.learn(img, 12)
    assert vision.Counter(HERE.parent / "mdtool" / "models" / "digits.npz", user).read([img]) == (12, True)


def test_only_the_last_answer_for_a_picture_counts(tmp_path):
    user, digits = tmp_path / "user.npz", HERE.parent / "mdtool" / "models" / "digits.npz"
    img = np.random.default_rng(0).integers(0, 255, (24, 22), np.uint8)
    c = vision.Counter(digits, user)
    c.learn(img, 3)
    assert c.read([img]) == (3, True)
    c.learn(img, 4)
    assert c.read([img]) == (4, True) and vision.Counter(digits, user).read([img]) == (4, True)


def test_store_complete_and_partial(tmp_path):
    s = Store(tmp_path / "c.db")
    item = lambda c, r, n: {"card": c, "rarity": r, "count": n}
    s.save([item(1, "UR", 2), item(1, "UR", 1), item(2, "UR", 1), item(3, "SR", 3)])
    assert {r["card"]: r["count"] for r in s.all()} == {1: 3, 2: 1, 3: 3}
    s.save([item(1, "UR", 1)])
    assert {r["card"]: r["count"] for r in s.all()} == {1: 1, 2: 1, 3: 3}
    gone, = s.missing([item(1, "UR", 1)])  # SR was not recorded, so card 3 is not missing
    assert (gone["card"], gone["rarity"], gone["art"], gone["count"]) == (2, "UR", 2, 1)
    s.remove(2, "UR", 2)
    assert {r["card"]: r["count"] for r in s.all()} == {1: 1, 3: 3}


def test_same_card_in_two_rarities_is_kept_apart(tmp_path):
    s = Store(tmp_path / "c.db")
    s.save([{"card": 1, "rarity": "UR", "count": 2}])
    s.save([{"card": 1, "rarity": "SR", "count": 3}])
    assert {(r["card"], r["rarity"]): r["count"] for r in s.all()} == {(1, "UR"): 2, (1, "SR"): 3}
    s.set_copies(1, "SR", 1, [1, 0, 0])
    assert {(r["card"], r["rarity"]): r["count"] for r in s.all()} == {(1, "UR"): 2, (1, "SR"): 1}


def test_old_database_is_upgraded(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "c.db")
    db.execute("create table cards (card integer primary key, rarity text not null, count integer not null,"
               " tiles text not null, updated text not null)")
    db.execute("insert into cards values (1, 'UR', 2, '2', 'x')")
    db.commit()
    db.close()
    for _ in range(2):
        s = Store(tmp_path / "c.db")
        assert [(r["card"], r["rarity"], r["count"]) for r in s.all()] == [(1, "UR", 2)]


def test_arts_and_finishes_of_recorded_tiles(frames, library, counter):
    scan = Scan()
    for f in frames:
        scan.add(f)
    got = {(t["row"], t["col"]): t for t in scan.results(counter, FinishReader(HERE.parent / "mdtool" / "models" / "finish.npz"))}
    assert [got[0, c]["finish"] for c in range(3)] == ["basic", "shiny", "royal"]  # one card, three finishes
    split = {}
    for t in got.values():
        split.setdefault((t["card"], t["art"], t["finish"]), []).append(t)
    assert all(len(v) == 1 for v in split.values())
    assert any(t["art"] != t["card"] for t in got.values())


def test_repeated_finish_is_flagged(frames, counter):
    class Same:
        def read(self, tiles):
            return "basic", True
    scan = Scan()
    scan.add(frames[0])
    flags = {t["col"]: t["finish_ok"] for t in scan.results(counter, Same()) if t["row"] == 0}
    assert not any(flags[c] for c in range(3))


def test_r_and_n_cards_are_left_out(frames, counter):
    import copy
    frame = copy.deepcopy(frames[0])
    for t in frame[1]:
        t.rarity = "N"
    scan = Scan()
    scan.add(frame)
    rows = {t["row"] for t in scan.results(counter, FinishReader(HERE.parent / "mdtool" / "models" / "finish.npz"))}
    assert 0 in rows and 1 not in rows


def test_store_splits_arts_and_finishes(tmp_path):
    s = Store(tmp_path / "c.db")
    item = lambda art, f, n: {"card": 5, "rarity": "UR", "art": art, "finish": f, "count": n}
    s.save([item(6, "royal", 1), item(5, "basic", 3), item(5, "shiny", 1)])
    r, = s.all()
    assert r["count"] == 5 and r["arts"] == [{"art": 5, "counts": [3, 1, 0]}, {"art": 6, "counts": [0, 0, 1]}]
    s.set_copies(5, "UR", 5, [2, 0, 0])
    r, = s.all()
    assert r["count"] == 3 and r["arts"][0]["counts"] == [2, 0, 0]
    s.save([item(5, "basic", 1)])  # a new scan replaces this art; the other one is asked about
    r, = s.all()
    assert r["count"] == 2 and r["arts"] == [{"art": 5, "counts": [1, 0, 0]}, {"art": 6, "counts": [0, 0, 1]}]
    assert [(m["art"], m["counts"]) for m in s.missing([item(5, "basic", 1)])] == [(6, [0, 0, 1])]
    with pytest.raises(ValueError):
        s.set_copies(5, "UR", 5, [1, 2])


def test_changes_and_undo(tmp_path):
    s = Store(tmp_path / "c.db")
    item = lambda c, f, n: {"card": c, "rarity": "UR", "finish": f, "count": n}
    assert s.changes() == ([], 0)
    s.save([item(1, "basic", 1), item(2, "basic", 3), item(3, "royal", 1), item(4, "basic", 1)])
    before = s.all()
    s.save([item(1, "basic", 2), item(2, "basic", 2), item(3, "basic", 1), item(4, "basic", 1), item(5, "shiny", 1)])
    s.remove(4, "UR", 4)
    got = {c["card"]: (c["kind"], c["before"], c["after"]) for c in s.changes()[0]}
    assert got == {1: ("more", [1, 0, 0], [2, 0, 0]), 2: ("fewer", [3, 0, 0], [2, 0, 0]),
                   3: ("finish", [0, 0, 1], [1, 0, 0]), 4: ("gone", [1, 0, 0], None), 5: ("new", None, [0, 1, 0])}
    s.undo()
    assert s.all() == before


def test_overframe_art_is_told_from_alternate_art(library):
    # All eight that the game's own "overframe" filter shows in a real collection.
    for art in (44001994, 70405002, 88570004, 41350418, 9603253, 32828467, 40366668, 44146296):
        assert library.art_kind(library.canon[art], art) == "over", art
    # Ordinary alternate art, two of them on a frame of another colour than the original's.
    for art in (14558128, 63288574, 10000012, 10000002):
        assert library.art_kind(library.canon.get(art, art), art) == "alt", art
    assert library.art_kind(44001993, 44001993) == "normal"
