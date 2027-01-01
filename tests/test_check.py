import copy

import cv2
import numpy as np
import pytest

from mdtool import panel, vision
from mdtool.autoscroll import POINTER, AutoScroller
from mdtool.check import CardClicker, StopCheck
from mdtool.server import App
from mdtool.stitch import Scan
from test_autoscroll import FakeGame
from test_mdtool import HERE, frames  # noqa: F401 (fixture)


@pytest.fixture(scope="module")
def reader():
    return panel.PanelReader(HERE.parent / "mdtool" / "models" / "panel_digits.npz")


def shot(name):
    path = HERE / "panels" / f"{name}.png"
    if not path.exists():
        pytest.skip("no screenshots in tests/panels")
    return cv2.imread(str(path))


def test_real_panels(reader, library):
    p = reader.read(shot("royal_3_3_3_free3"), library)
    assert (p.card, p.rarity, p.finish, p.owned, p.count, p.free) == (76072561, "UR", "royal", (3, 3, 3), 3, 3)
    p = reader.read(shot("basic_7_1_0_free0"), library)
    assert (p.card, p.rarity, p.finish, p.owned, p.count, p.free) == (55470553, "UR", "basic", (7, 1, 0), 7, 0)
    p = reader.read(shot("basic_1_0_0_free1_overframe"), library)
    assert (p.card, p.rarity, p.finish, p.owned, p.count, p.free) == (44001993, "UR", "basic", (1, 0, 0), 1, 1)


def test_contradicting_panel_is_refused(reader):
    good, zero = shot("royal_3_3_3_free3"), shot("basic_7_1_0_free0")
    x0, y0, x1, y1 = panel.FREE
    mixed = good.copy()
    mixed[y0:y1, x0:x1] = zero[y0:y1, x0:x1]  # says 0, but the button is lit
    assert reader.numbers(good) and reader.numbers(mixed) is None
    hidden = good.copy()
    hidden[y0:y1, x0 + 50:x1] = 200  # covered digit
    assert reader.numbers(hidden) is None


class ClickGame(FakeGame):
    """Adds a detail panel that follows the selected tile after a delay."""

    def __init__(self, library, **more):
        super().__init__(library, 110, rows=8)
        self.clicks, self.selected, self.since, self.broken, self.adds = [], None, 0, False, False
        self.deck_size = 40

    def click(self, point):
        col = int((point[0] - 883) // 58.6)
        row = round((point[1] - 38 - 209 - 6.5 + self.y) / 95.4)
        self.clicks.append(row * 6 + col)
        self.pointer = point
        if not self.broken:
            self.selected, self.since = row * 6 + col, self.now
        if self.adds:
            self.deck_size += 1
        return True

    def shown(self):
        return self.selected if self.selected is not None and self.now - self.since > 0.3 else None

    def grab(self):
        img, status = super().grab()
        if img is not None:
            cv2.putText(img, str(self.deck_size), (482, 136), 0, 0.6, (255,) * 3, 2)
            if self.shown() is not None:
                cv2.putText(img, f"card {self.shown()}", (45, 125), 0, 0.6, (255,) * 3, 2)
        return img, status


def run(tmp_path, library, game, todo, monkeypatch):
    app = App(tmp_path)
    app.library = library
    app.store.save([{"card": c, "rarity": "SR", "count": 2} for c in game.cards])
    app.check = {"cards": set(), "last": None}

    def read(img):  # stands in for the pixels, which test_real_panels covers
        i = game.shown()
        return i is not None and panel.Panel(game.cards[i], 1, "SR", "basic", (2, 0, 0), 2, i % 3) or None

    monkeypatch.setattr(app, "_read_panel", read)
    log = []
    status = app._click_through(todo, "SR", game.grab, game.wait, log.append, game, lambda: game.now)
    return status, app.store.free(), log


def test_clicks_each_wanted_card_once(tmp_path, library, monkeypatch):
    game = ClickGame(library)
    want = list(range(0, 48, 5))
    status, free, _ = run(tmp_path, library, game, {game.cards[i] for i in want}, monkeypatch)
    assert status == "finished" and sorted(game.clicks) == want
    assert free == {(game.cards[i], "SR"): {"basic": [2, i % 3]} for i in want}


def test_stops_when_a_click_changes_the_deck(tmp_path, library, monkeypatch):
    game = ClickGame(library)
    game.adds = True
    status, _, _ = run(tmp_path, library, game, set(game.cards), monkeypatch)
    assert status == "deck_changed" and len(game.clicks) == 1


def test_stops_when_clicks_do_nothing(tmp_path, library, monkeypatch):
    game = ClickGame(library)
    game.broken = True
    status, free, _ = run(tmp_path, library, game, set(game.cards), monkeypatch)
    assert status == "click_failed" and len(game.clicks) == 3 and not free


def test_moving_the_mouse_away_stops_clicking(tmp_path, library, monkeypatch):
    game, seen = ClickGame(library), []
    wait = game.wait

    def nudge(s):
        if len(game.clicks) == 2:
            seen.append(1)
            game.pointer = (200, 200) if len(seen) < 60 else (1000, 400)
        return wait(s)

    game.wait = nudge
    want = [0, 1, 2, 3]
    status, free, log = run(tmp_path, library, game, {game.cards[i] for i in want}, monkeypatch)
    assert "auto_hold" in log and status == "finished" and sorted(set(game.clicks)) == want and len(free) == 4


def test_real_mouse_refuses_points_outside_the_list(monkeypatch):
    from mdtool import autoscroll
    monkeypatch.setattr(autoscroll, "send_mouse", lambda *a: pytest.fail("clicked"))
    monkeypatch.setattr(autoscroll.WindowsMouse, "place", lambda *a: pytest.fail("moved"))
    for point in ((100, 640), (240, 640), (600, 300), (1060, 60)):  # dismantle, craft, deck, save
        assert autoscroll.WindowsMouse().click(point) is False


def record(tmp_path, library, game, monkeypatch, doubtful):
    """A recording that clicks the cards in `doubtful`; their panel says shiny, 2 copies."""
    app = App(tmp_path)
    app.library, app.scan, app.confirmed = library, Scan(), {}

    def read(img):
        i = game.shown()
        return i is not None and panel.Panel(game.cards[i], 1, "SR", "shiny", (0, 2, 0), 2, 0) or None

    monkeypatch.setattr(app, "_read_panel", read)
    monkeypatch.setattr(app, "_unclear", lambda tiles, end: [(k, t) for k, t in tiles if t.card in doubtful])
    visit = app._visitor(game.grab, game, game.wait, lambda: game.now)
    try:
        status = AutoScroller(game.grab, game, app._frame, game.wait, lambda s: None, lambda: game.now, visit).run()
    except StopCheck as e:
        status = str(e)
    monkeypatch.setattr(app, "save", lambda: None)  # keep the tiles to look at
    app.stop()
    return status, {t["row"] * 6 + t["col"]: t for t in app.review}


def test_recording_clicks_only_doubtful_cards(tmp_path, library, monkeypatch):
    game = ClickGame(library)
    want = [3, 20, 21, 47]
    status, got = record(tmp_path, library, game, monkeypatch, {game.cards[i] for i in want})
    assert status == "finished" and sorted(game.clicks) == want and len(got) == 48
    for i in want:
        assert (got[i]["finish"], got[i]["finish_ok"], got[i]["count"], got[i]["count_ok"]) == ("shiny", True, 2, True)


def test_recording_goes_on_when_clicks_do_nothing(tmp_path, library, monkeypatch):
    game = ClickGame(library)
    game.broken = True
    status, got = record(tmp_path, library, game, monkeypatch, set(game.cards))
    assert status == "finished" and len(game.clicks) == 3 and len(got) == 48


def test_recording_stops_when_a_click_changes_the_deck(tmp_path, library, monkeypatch):
    game = ClickGame(library)
    game.adds = True
    status, _ = record(tmp_path, library, game, monkeypatch, set(game.cards))
    assert status == "deck_changed" and len(game.clicks) == 1


def test_overframe_finish_is_read_from_the_panel_or_left_to_the_user(tmp_path, library):
    app = App(tmp_path)
    app.library, app.scan, app.confirmed = library, Scan(), {}
    rows = vision.read_frame(shot("basic_1_0_0_free1_overframe"), library)
    app.scan.add(rows)
    assert len([k for k, _ in app._unclear(app._keyed(rows, app.scan), False) if k[0] * 6 + k[1] < 8]) == 8
    item = lambda: {"row": 0, "col": 0, "card": 44001993, "art": 44001994, "count": 1, "count_ok": False,
                    "finish": "royal", "finish_sure": True, "card_ok": True, "rarity": "UR"}
    out = app._confirm([item()])
    assert (out[0]["finish"], out[0]["finish_ok"]) == ("basic", False)
    app.confirmed[0, 0] = app.panels.read(shot("basic_1_0_0_free1_overframe"), library)
    out = app._confirm([item()])
    assert (out[0]["finish"], out[0]["finish_ok"], out[0]["count_ok"]) == ("basic", True, True)
    out = app._confirm([{**item(), "card": 55470553, "art": 55470553, "card_ok": False}])
    assert (out[0]["card"], out[0]["card_ok"], out[0]["finish_ok"]) == (44001993, True, True)
    app.confirmed[0, 0].count = 0  # shown in the list but not owned
    assert app._confirm([item()]) == []


def test_unclear_tiles_are_picked_from_all_views(tmp_path, library, frames):
    app = App(tmp_path)
    app.library, app.scan = library, Scan()
    rows = copy.deepcopy(frames[0])
    app.scan.add(rows)
    tiles = app._keyed(rows, app.scan)
    picked = lambda end=False: [k for k, _ in app._unclear(tiles, end)]
    clear = [(k, t) for k, t in tiles if k not in picked(True)]
    assert len(clear) >= 4
    (name, a), (hidden, b), (noisy, c), _ = clear[:4]
    a.score = 0
    b.count_img = None
    c.count_img = np.random.default_rng(0).integers(0, 255, c.count_img.shape, np.uint8)
    assert name in picked() and noisy in picked() and hidden not in picked()
    assert hidden in picked(True)  # nothing more will come into view


def test_unclear_name_is_taken_from_the_panel(library):
    game = ClickGame(library)
    game.place(POINTER)
    game.wait(1), game.grab(), game.wait(1)
    image = vision.normalise(game.grab()[0])
    tile = vision.read_frame(image, library)[0][1]
    tile.score, tile.card = 0, 1  # the list misread it
    read = lambda img: panel.Panel(game.cards[game.shown()], 1, tile.rarity, "basic", (1, 0, 0), 1, 0) \
        if game.shown() is not None else None
    got = []
    CardClicker(game.grab, game, read, lambda t: True, lambda p, *a: got.append(p.card), game.wait,
                lambda: game.now).visit([((0, 1), tile)])
    assert got == [game.cards[1]]


class Ended:
    """A recorder that has come to an end."""
    job, error = None, ""

    def __init__(self, status, auto=True):
        self.status, self.auto = status, auto

    def stop(self):
        pass


def finish(app, library, status, **odd):
    """Ends a recording of three cards; `odd` changes the first one."""
    tiles = [{"row": 0, "col": c, "card": card, "art": card, "rarity": "UR", "count": 1, "card_ok": True, "count_ok": True,
              "finish": "basic", "finish_sure": True, "finish_ok": True, **(odd if c == 0 else {})}
             for c, card in enumerate(sorted(library.ja)[:3])]
    app.library, app.confirmed, app.recorder = library, {}, Ended(status)
    app.scan = type("S", (), {"lost": False, "origin": 0, "tiles": lambda s: [(0, c, 0) for c in range(3)],
                              "results": lambda s, *a: tiles})()
    return app.stop()


def test_clear_recording_is_saved_and_can_be_undone(tmp_path, library):
    app = App(tmp_path)
    app.store.save([{"card": 44001993, "art": 44001994, "rarity": "UR", "finish": "royal", "count": 1}])
    before = app.store.all()
    assert finish(app, library, "finished") == {"found": 3, "saved": True} and not app.review
    last = app.last_save()
    assert [c["kind"] for c in last["changes"]] == ["new"] * 3
    assert [(m["card"], m["art"]) for m in last["missing"]] == [(44001993, 44001994)]
    assert len(app.store.all()) == 4  # nothing is removed without asking
    app.drop_missing([0])
    assert len(app.store.all()) == 3 and app.last_save()["missing"] == []
    again = App(tmp_path)  # undo still works after a restart
    again.library = library
    again.undo()
    assert again.store.all() == before and again.last_save() is None


@pytest.mark.parametrize("status, odd", [
    ("finished", {"card_ok": False}), ("finished", {"count_ok": False}), ("finished", {"finish_sure": False}),
    ("stuck", {}), ("deck_changed", {}), ("error", {})])
def test_unclear_recording_waits_for_the_user(tmp_path, library, status, odd):
    app = App(tmp_path)
    assert finish(app, library, status, **odd) == {"found": 3, "saved": False}
    assert len(app.review) == 3 and app.store.all() == [] and bool(app.warnings()) == (status != "finished")
    app.save()
    assert len(app.store.all()) == 3


def test_recording_cut_short_asks_about_no_missing_cards(tmp_path, library):
    app = App(tmp_path)
    app.store.save([{"card": 44001993, "rarity": "UR", "count": 1}])
    assert finish(app, library, "stopped")["saved"]
    assert app.last_save()["missing"] == [] and not app.last_save()["whole"] and len(app.store.all()) == 4


def test_count_is_learned_once_it_is_saved(tmp_path, library, monkeypatch):
    app, learned = App(tmp_path), []
    monkeypatch.setattr(app.counter, "learn", lambda img, n: learned.append(n))
    finish(app, library, "finished", count_ok=False, count_img=np.zeros((24, 22), np.uint8))
    for n in (2, 3, 4, 3):  # the arrows of the number field
        app.edit(0, count=n)
    assert learned == [] and app.review[0]["count"] == 3
    app.save()
    assert learned == [3]
