"""Reads one frame of the deck editor: finds card rows, rarity badges, art and counts.

Coordinates refer to the game's client area scaled to 1280x720.
"""
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .library import describe
from .i18n import tr

W, H = 1280, 720
X0, DX, COLS = 883.0, 58.6, 6
DY = 95.4
CARD_W, CARD_H = 53, 77
TOP, BOTTOM = 209, 669
COUNT = (34, 56, 56, 80)  # x0, x1, y0, y1 inside a tile
MATCH_OK = 0.78
MARGIN_OK = 0.10


@dataclass(eq=False)
class Tile:
    rarity: str
    card: int
    score: float
    margin: float
    count_img: np.ndarray | None = None
    image: np.ndarray = field(default=None, repr=False)
    loading: bool = False
    x: int = 0
    y: int = 0
    art: int = 0

    @property
    def sure(self):
        if self.loading:
            return False
        return (self.score >= MATCH_OK and self.margin >= MARGIN_OK) or (
            self.score >= 0.93 and self.margin >= 0.05)  # near-exact art with a lookalike


def normalise(client_bgr):
    h, w = client_bgr.shape[:2]
    if abs(w / h - W / H) > 0.03:
        raise ValueError(tr("游戏画面不是 16:9（当前 {0}x{1}），请调整窗口", w, h))
    if (w, h) == (W, H):
        return client_bgr
    return cv2.resize(client_bgr, (W, H), interpolation=cv2.INTER_AREA if w > W else cv2.INTER_CUBIC)


def rarity_at(img, x, y):
    return rarity_of(img[max(y + 2, 0):y + 5, x + 34:x + 38])


def rarity_of(patch):
    """Rarity from the colour of a badge, or None."""
    if patch.size == 0:
        return None
    h, s, v = cv2.cvtColor(np.uint8([[patch.reshape(-1, 3).mean(0)]]), cv2.COLOR_BGR2HSV)[0, 0]
    if v > 200 and s > 90:
        if 125 <= h <= 150:
            return "UR"
        if 8 <= h <= 24:
            return "SR"
        if 100 <= h < 120:
            return "R"
    if 85 <= v <= 190 and s < 40:
        return "N"
    return None


def still_loading(img):
    """Whether any card picture on the screen hasn't loaded."""
    spots = [(round(top), round(X0 + DX * c)) for top in find_rows(img) for c in range(COLS)]
    return any(rarity_at(img, x, y) and is_loading(img[y:y + CARD_H, x:x + CARD_W]) for y, x in spots)


def is_loading(tile):
    """The game shows near-black art until a card picture has loaded.

    A few real cards are this dark too; they end up flagged for review instead of guessed.
    """
    art = cv2.cvtColor(tile[16:50, 7:46], cv2.COLOR_BGR2GRAY)
    return float(np.percentile(art, 90)) < 40


def find_rows(img):
    """Row tops for the current scroll offset, or [] when no card list is visible."""
    gray = cv2.cvtColor(img[TOP:BOTTOM], cv2.COLOR_BGR2GRAY).astype(np.float32)
    prof = np.mean([gray[:, round(X0 + DX * c) + 1:round(X0 + DX * c) + 4].mean(1)
                    for c in range(COLS)], 0)
    y = np.arange(len(prof))
    best = (-1e9, 0.0)
    for off in np.arange(0, DY, 0.5):
        phase = (y - off) % DY
        card, gap = prof[phase < CARD_H], prof[phase >= CARD_H + 1]
        # Leading and trailing edges must sit exactly on the brightness steps.
        edge = prof[(phase >= 1) & (phase < 4)].mean() - prof[phase >= DY - 3].mean()
        best = max(best, (float(card.mean() - gap.mean() + edge), float(off)))
    score, off = best
    if score < 25:
        return []
    tops = [TOP + off + DY * k for k in range(-1, 6)]
    return [t for t in tops if t >= TOP - 1 and t + 60 <= BOTTOM]


def read_frame(img, library):
    """Returns rows of six entries, each a Tile or None for an empty slot."""
    rows, jobs, variants = [], [], []
    for top in find_rows(img):
        y = round(top)
        row = [None] * COLS
        for c in range(COLS):
            x = round(X0 + DX * c)
            rarity = rarity_at(img, x, y)
            if rarity is None:
                continue
            variants.append([describe(img[y + dy:y + dy + CARD_H, x + dx:x + dx + CARD_W])
                             for dy in (-1, 0, 1) for dx in (-1, 0, 1)])
            count = None
            if y + COUNT[3] <= BOTTOM:
                count = img[y + COUNT[2]:y + COUNT[3], x + COUNT[0]:x + COUNT[1]].copy()
            jobs.append((row, c, rarity, count, img[y:y + CARD_H, x:x + CARD_W].copy(), x, y))
        rows.append(row)
    if jobs:
        for (row, c, rarity, count, image, x, y), (card, score, margin, art) in zip(
                jobs, library.match(np.array(variants, np.float32))):
            row[c] = Tile(rarity, card, score, margin, count, image, is_loading(image), x, y, art)
    return [r for r in rows if any(r)]


class Counter:
    """Nearest-template reader for the owned count. Learns from manual corrections."""
    OK, MARGIN = 0.90, 0.03
    # There are no samples of 9 and of "9+", and few of 8. They resemble these digits most,
    # so a near match here is sent to review rather than trusted.
    STRICT, LOOKALIKE = 0.96, {"3", "5", "6", "8"}

    def __init__(self, *paths):
        self.user_path = Path(paths[-1])
        self.bank = []
        for p in paths:
            if Path(p).exists():
                with np.load(p) as z:
                    self.bank += [(str(l), i) for l, i in zip(z["labels"], z["images"])]
        self.user = []
        if len(paths) > 1 and self.user_path.exists():
            with np.load(self.user_path) as z:
                self.user = [(str(l), i) for l, i in zip(z["labels"], z["images"])]

    @staticmethod
    def _gray(img):
        return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img

    def read_one(self, img):
        """Best (score, horizontal shift) per label. A lone digit sits in the middle: shift 0."""
        best = {}
        g = self._gray(img)[3:23, 5:21]
        for label, t in self.bank:
            m = cv2.matchTemplate(g, t[6:20, 8:18], cv2.TM_CCOEFF_NORMED)
            _, s, _, (x, _) = cv2.minMaxLoc(m)
            if s > best.get(label, (-1, 0))[0]:
                best[label] = (float(s), x - 3)
        return best

    def read(self, images):
        """Combines several views of one tile. Returns (count, certain)."""
        total = {}
        for img in images[:5]:
            for label, hit in self.read_one(img).items():
                total[label] = max(total.get(label, (-1, 0)), hit)
        if not total:
            return 1, False
        order = sorted(total.items(), key=lambda kv: -kv[1][0])
        label, (s, shift) = order[0]
        margin = s - order[1][1][0] if len(order) > 1 else 1.0
        need = self.STRICT if label in self.LOOKALIKE else self.OK
        # The units digit of a two-digit count is pushed right, so an off-centre hit is suspect.
        return int(label), s >= need and margin >= self.MARGIN and abs(shift) <= 1

    def learn(self, img, count):
        g = self._gray(img)
        for known in (self.bank, self.user):  # a picture has one right answer
            known[:] = [(l, i) for l, i in known if not np.array_equal(i, g)] + [(str(count), g)]
        np.savez(self.user_path, labels=[l for l, _ in self.user], images=[i for _, i in self.user])
