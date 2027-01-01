"""Runs the scroller against a simulated card list drawn from real card pictures."""
import cv2
import numpy as np
import pytest

from mdtool import vision
from mdtool.autoscroll import AutoScroller
from mdtool.stitch import Scan

ROWS = 16
VIEW = vision.BOTTOM - vision.TOP


class FakeGame:
    """Smooth scrolling, pictures that load late, and a clock that only moves on wait()."""

    def __init__(self, library, notch, rows=ROWS, load_time=0.5):
        self.now = self.y = self.target = 0.0
        self.notch, self.load_time, self.seen = notch, load_time, {}
        self.pointer, self.front, self.wheels = (100, 100), True, []
        self.blocked, self.max_time = False, 600
        self.cards = [int(i) for i in library.ids[np.arange(rows * 6) * 97]]
        self.cards = [int(library.canon[c]) for c in self.cards]
        self.tiles = []
        for c in self.cards:
            raw = np.fromfile(library.picture(c), np.uint8)
            t = cv2.resize(cv2.imdecode(raw, 1), (53, 77), interpolation=cv2.INTER_AREA)
            t[1:6, 32:50] = cv2.cvtColor(np.uint8([[[14, 130, 253]]]), cv2.COLOR_HSV2BGR)[0, 0]
            self.tiles.append(t)
        self.limit = max(0, rows * vision.DY + 20 - VIEW)

    def wait(self, s):
        self.now += s
        self.y += (self.target - self.y) * min(1, s * 8)
        if abs(self.target - self.y) < 1:
            self.y = self.target
        assert self.now < self.max_time, "scroller never ended"
        return False

    def grab(self):
        if not self.front:
            return None, "paused"
        img = np.full((720, 1280, 3), 30, np.uint8)
        for i, t in enumerate(self.tiles):
            y = round(vision.TOP + 6.5 + i // 6 * vision.DY - self.y)
            if vision.TOP - 77 < y < vision.BOTTOM:
                first = self.seen.setdefault(i, self.now)
                if self.now - first < self.load_time:
                    t = t.copy()
                    t[10:55, 4:49] = 8
                x = round(vision.X0 + i % 6 * vision.DX)
                img[y:y + 77, x:x + 53] = t[:720 - y]
        img[:vision.TOP] = 30
        img[vision.BOTTOM:] = 30
        return img, "ok"

    # mouse
    def position(self):
        return self.pointer

    def place(self, p):
        self.pointer = p

    def on_game(self):
        return self.front

    def wheel(self, n):
        self.wheels.append(n)
        if not self.blocked:
            self.target = min(self.limit, max(0, self.target - n * self.notch))


def play(game, library, tick=None):
    scan, log = Scan(), []

    def on_frame(img):
        rows = vision.read_frame(img, library)
        placed = scan.add(rows)
        if tick:
            tick(game)
        return {"rows": len(rows), "placed": placed, "pos": scan.last,
                "loading": any(t and t.loading for r in rows for t in r)}

    result = AutoScroller(game.grab, game, on_frame, game.wait, log.append, lambda: game.now).run()
    got = {(r, c): v[0].card for r, c, v in scan.tiles()}
    return result, got, log


def downs(game):
    return sum(n < 0 for n in game.wheels)


def expected(game):
    return {(i // 6, i % 6): c for i, c in enumerate(game.cards)}


@pytest.mark.parametrize("notch", [30, 110, 290])
def test_reads_whole_list_at_any_wheel_speed(library, notch):
    game = FakeGame(library, notch)
    result, got, _ = play(game, library)
    assert result == "finished" and got == expected(game)


def test_scrolls_back_after_a_jump(library):
    game, done = FakeGame(library, 110), []

    def jump(g):
        if downs(g) == 3 and not done:
            done.append(1)
            g.target = min(g.limit, g.target + 700)

    result, got, _ = play(game, library, jump)
    assert result == "finished" and any(n > 0 for n in game.wheels[game.wheels.index(-1):]) and got == expected(game)


def test_moving_the_mouse_away_pauses(library):
    game, held = FakeGame(library, 110, rows=8), []

    def away(g):
        if downs(g) == 1:
            held.append(1)
            g.pointer = (200, 200) if len(held) < 6 else (1000, 400)

    result, got, log = play(game, library, away)
    assert len(held) >= 6 and "auto_hold" in log  # no wheel was sent while held
    assert result == "finished" and got == expected(game)


def test_no_wheel_without_list_or_focus(library):
    game = FakeGame(library, 110)
    game.tiles, game.max_time = [], 20
    with pytest.raises(AssertionError, match="never ended"):
        play(game, library)
    assert game.wheels == []
    game = FakeGame(library, 110)
    game.front, game.max_time = False, 20
    with pytest.raises(AssertionError, match="never ended"):
        play(game, library)
    assert game.wheels == [] and game.pointer == (100, 100)


def test_ignored_wheel_is_reported(library):
    game = FakeGame(library, 110)
    game.blocked = True
    assert play(game, library)[0] == "no_move"


def test_stops_after_the_wanted_rarities(library):
    game = FakeGame(library, 110)
    result = AutoScroller(game.grab, game, lambda img: {"rows": 4, "placed": True, "pos": downs(game), "loading": False,
                                                        "wanted": downs(game) < 2},
                          game.wait, lambda s: None, lambda: game.now).run()
    assert result == "past" and downs(game) == 6


@pytest.mark.parametrize("notch, load_time", [(110, 0.5), (30, 1.6)])
def test_starts_at_the_top_wherever_the_list_was(library, notch, load_time):
    game = FakeGame(library, notch, load_time=load_time)
    game.y = game.target = game.limit  # left at the end by the last run
    result, got, log = play(game, library)
    assert result == "finished" and got == expected(game) and "rewind" in log


def test_going_to_the_top_pauses_with_the_mouse(library):
    game = FakeGame(library, 30)
    game.y = game.target = game.limit
    wheel, place = game.wheel, game.place

    def leave(n):
        wheel(n)
        if len(game.wheels) == 2:
            game.pointer, game.left = (200, 200), game.now

    def grab(real=game.grab):
        if game.pointer == (200, 200) and game.now > game.left + 3:
            assert len(game.wheels) == 2  # nothing was sent meanwhile
            place((1000, 400))
        return real()

    game.wheel, game.grab = leave, grab
    result, got, log = play(game, library)
    assert "auto_hold" in log and result == "finished" and got == expected(game)
