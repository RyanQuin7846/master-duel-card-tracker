"""Reads the detail panel on the left of the deck editor for the selected card.

It shows how many plain/shiny/royal copies are owned, which of the three is selected (a
small yellow marker) and how many of the selected finish can be dismantled.
"""
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .library import describe
from .vision import rarity_of

ART = (44, 134, 95, 138)  # x, y, w, h of the card picture
OWNED = (196, 233, 302, 252)  # x0, y0, x1, y1 of "3/3/3"
FREE = (240, 257, 302, 275)
MARKER = (196, 223, 302, 232)
BUTTON = (44, 617, 70, 655)
BADGE = (117, 123, 121, 131)
BASE_W, BASE_H = 16, 22
FINISHES = ("basic", "shiny", "royal")
SURE, GAP = 0.80, 0.05


def glyphs(img, box):
    """Separate characters, left to right: [(x centre, normalised picture)]."""
    x0, y0, x1, y1 = box
    g = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    n, _, stats, _ = cv2.connectedComponentsWithStats((g > 120).astype(np.uint8), connectivity=8)
    out = []
    for x, y, w, h, area in sorted(map(tuple, stats[1:])):
        if h >= 9 and w <= 14 and area >= 10:
            out.append((x0 + x + w / 2, _normal(g[y:y + h, x:x + w])))
    return out


def _normal(g):
    h, w = g.shape
    width = min(BASE_W, max(1, round(w * BASE_H / h)))
    small = cv2.resize(g.astype(np.float32), (width, BASE_H), interpolation=cv2.INTER_AREA)
    out = np.zeros((BASE_H, BASE_W), np.float32)
    left = (BASE_W - width) // 2
    out[:, left:left + width] = np.maximum(small - 60, 0)
    return cv2.GaussianBlur(out, (0, 0), 0.8)


def _vector(g):
    v = (g - g.mean()).ravel()
    return v / max(float(np.linalg.norm(v)), 1e-6)


@dataclass
class Panel:
    card: int
    score: float
    rarity: str | None
    finish: str
    owned: tuple
    count: int  # copies of the selected finish
    free: int  # of those, copies that can be dismantled
    art: int = 0


class PanelReader:
    def __init__(self, path):
        with np.load(Path(path)) as z:
            self.labels = [str(x) for x in z["labels"]]
            self.vectors = np.array([_vector(i) for i in z["images"]])

    def char(self, glyph):
        s = self.vectors @ _vector(glyph)
        best = int(s.argmax())
        label = self.labels[best]
        rival = max((float(v) for v, l in zip(s, self.labels) if l != label), default=-1)
        return label, s[best] >= SURE and s[best] - rival >= GAP

    def text(self, img, box):
        """(text, centres) or None when any character is doubtful."""
        found = [(x, *self.char(g)) for x, g in glyphs(img, box)]
        if not found or not all(ok for *_, ok in found):
            return None
        return "".join(c for _, c, _ in found), [x for x, *_ in found]

    def numbers(self, img):
        """(owned per finish, selected index, free) or None unless everything agrees."""
        owned, free = self.text(img, OWNED), self.text(img, FREE)
        if not owned or not free or not free[0].isdigit():
            return None
        parts = owned[0].split("/")
        if len(parts) != 3 or not all(p.isdigit() for p in parts):
            return None
        x0, y0, x1, y1 = MARKER
        b, g, r = cv2.split(img[y0:y1, x0:x1].astype(np.int16))
        xs = np.nonzero((r > 180) & (g > 110) & (b < 90))[1]
        if len(xs) < 5:
            return None
        centres, at = [], 0
        for p in parts:
            centres.append(np.mean(owned[1][at:at + len(p)]))
            at += len(p) + 1
        gaps = np.abs(np.array(centres) - (x0 + xs.mean()))
        which = int(gaps.argmin())
        values, n = tuple(map(int, parts)), int(free[0])
        if gaps[which] > 6 or n > values[which] or (n > 0) != self.can_dismantle(img):
            return None
        return values, which, n

    @staticmethod
    def can_dismantle(img):
        """The red button is dimmed when nothing can be dismantled."""
        x0, y0, x1, y1 = BUTTON
        return float(np.median(img[y0:y1, x0:x1, 2])) > 95

    def read(self, img, library):
        numbers = self.numbers(img)
        if numbers is None:
            return None
        x, y, w, h = ART
        views = [describe(img[y + dy:y + dy + h, x + dx:x + dx + w]) for dy in (-2, 0, 2) for dx in (-2, 0, 2)]
        card, score, margin, art = library.match(np.array([views], np.float32))[0]
        if score < 0.7 or margin < 0.05:
            return None
        bx0, by0, bx1, by1 = BADGE
        values, which, free = numbers
        return Panel(card, score, rarity_of(img[by0:by1, bx0:bx1]), FINISHES[which], values, values[which], free, art)
