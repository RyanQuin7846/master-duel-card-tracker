"""Reads the detail panel card by card: how many copies can be dismantled, or which finish a card has.

CardClicker selects cards with a left click inside the card list, and only there. It stops
at once if the deck changes or the list disappears. PanelWatcher sends nothing: the player
clicks and it reads along.
"""
import cv2
import numpy as np

from . import vision
from .autoscroll import LIST_BOX, POINTER

DECK_COUNTS = ((480, 118, 515, 140), (480, 498, 515, 520))
PANEL_TEXT = (150, 222, 303, 276)
NAME = (38, 104, 262, 132)
CLICK_TIMEOUT = 1.6
SAME_CARD_WAIT = 0.8
FAIL_LIMIT = 3


class StopCheck(Exception):
    """Carries the status shown to the user."""


def _bright(img, box):
    x0, y0, x1, y1 = box
    return cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY) > 130


def _differs(a, b, boxes, pixels):
    return any(np.count_nonzero(_bright(a, box) != _bright(b, box)) > pixels for box in boxes)


class CardClicker:
    def __init__(self, grab, mouse, read_panel, wanted, save, wait, clock):
        """read_panel(img) -> Panel or None; wanted(tile) -> bool; save(panel, rarity, slot)."""
        self.grab, self.mouse, self.read_panel, self.wanted = grab, mouse, read_panel, wanted
        self.save, self.wait, self.clock = save, wait, clock
        self.done, self.unread, self.fails = set(), [], 0
        self.deck = None

    def _image(self):
        img, _ = self.grab()
        return None if img is None else vision.normalise(img)

    def visit(self, tiles, end=False):
        """tiles: [(key, Tile)] on the settled screen. Returns False when it was interrupted."""
        for key, tile in tiles:
            if key in self.done or not self.wanted(tile):
                continue
            img = self._image()
            x, y = self.mouse.position()
            if img is None or not (LIST_BOX[0] <= x <= LIST_BOX[2] and LIST_BOX[1] <= y <= LIST_BOX[3]):
                return False
            if self.deck is None:
                self.deck = img
            if not self.mouse.click((tile.x + 26, tile.y + 38)):
                return False
            panel = self._await(img, tile)
            if panel == "interrupted":
                return False
            self.done.add(key)
            if panel is None:
                self.unread.append(tile.card)
                self.fails += 1
                if self.fails >= FAIL_LIMIT:
                    raise StopCheck("click_failed")
            else:
                self.fails = 0
                self.save(panel, tile.rarity, f"{key[0]},{key[1]}")
        self.mouse.place(POINTER)
        return True

    def _await(self, before, tile):
        """The panel of the clicked tile, or None. A card that the list left unclear is taken from the
        panel, but only once the panel has changed: before that it still shows the previous card."""
        start, last = self.clock(), None
        while self.clock() - start < CLICK_TIMEOUT:
            if self.wait(0.12):
                return "interrupted"
            img = self._image()
            if img is None:
                return "interrupted"
            if not vision.find_rows(img):
                raise StopCheck("left_list")
            if _differs(img, self.deck, DECK_COUNTS, 6):
                raise StopCheck("deck_changed")
            # Another finish of the same card changes only a few pixels; give that time to show.
            if not _differs(img, before, (PANEL_TEXT, NAME), 3) and (
                    not tile.sure or self.clock() - start < SAME_CARD_WAIT):
                continue
            p = self.read_panel(img)
            if p and (p.card == tile.card if tile.sure else p.rarity == tile.rarity):
                now = (p.card, p.finish, p.owned, p.free)
                if now == last:
                    return p
                last = now
        return None


class PanelWatcher:
    """Reads whatever card the player selects."""

    def __init__(self, grab, read_panel, save, wait, set_status):
        self.grab, self.read_panel, self.save = grab, read_panel, save
        self.wait, self.set_status = wait, set_status

    def run(self):
        last = saved = None
        while not self.wait(0.15):
            img, status = self.grab()
            if img is None:
                self.set_status(status)
                continue
            p = self.read_panel(vision.normalise(img))
            self.set_status("watching" if p else "no_panel")
            now = p and (p.card, p.rarity, p.finish, p.owned, p.free)
            if p and p.rarity and now == last and now != saved:
                self.save(p, p.rarity, f"{p.finish}:{p.count}")
                saved = now
            last = now
        return "stopped"
