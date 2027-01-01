"""Joins overlapping frames into one continuous list, so repeated rows are counted once."""
from .vision import COLS


class Scan:
    KEEP = 5  # views kept per tile

    def __init__(self):
        self.rows = []  # rows -> columns -> list[Tile], best match first
        self.frames = 0
        self.last = 0
        self.origin = 0  # rows added above the first one seen
        self.lost = False

    def _agreement(self, frame, pos):
        same = seen = 0
        for k, row in enumerate(frame):
            if not 0 <= pos + k < len(self.rows):
                continue
            for a, views in zip(row, self.rows[pos + k]):
                if a and views and a.sure and views[0].sure:
                    seen += 1
                    same += a.card == views[0].card
        return same, seen

    def add(self, frame):
        """Returns True when placed, False when it shares no row with what was seen so far."""
        if not frame:
            return True
        if not any(t and t.sure for row in frame for t in row):
            return True  # art still loading
        self.frames += 1
        pos = 0
        if self.rows:
            options = []
            for p in range(1 - len(frame), len(self.rows)):
                same, seen = self._agreement(frame, p)
                if same >= 4 and same / seen > 0.85:
                    options.append((same, -abs(p - self.last), p))
            if not options:
                self.lost = True
                return False
            pos = max(options)[2]
        self.lost = False
        if pos < 0:
            self.rows[:0] = [[[] for _ in range(COLS)] for _ in range(-pos)]
            self.origin -= pos
            pos = 0
        self.last = pos
        for k, row in enumerate(frame):
            while len(self.rows) <= pos + k:
                self.rows.append([[] for _ in range(COLS)])
            for views, tile in zip(self.rows[pos + k], row):
                if tile:
                    views.append(tile)
                    views.sort(key=lambda t: (t.loading, -t.score))
                    self._trim(views)
        return True

    def _trim(self, views):
        """Keep the best views, but never drop the only ones that show a count."""
        while len(views) > self.KEEP:
            counted = [t for t in views if t.count_img is not None]
            drop = next((t for t in reversed(views) if t.count_img is None or len(counted) > 3), views[-1])
            views.remove(drop)

    def tiles(self):
        return [(r, c, v) for r, row in enumerate(self.rows) for c, v in enumerate(row) if v]

    def results(self, counter, finishes, rarities=("UR", "SR"), only=None):
        """One record per tile, or per place in `only`. Other rarities only helped to line the screens up."""
        out = []
        for r, c, views in self.tiles():
            if only is not None and (r - self.origin, c) not in only:
                continue
            best = views[0]
            shots = [t.count_img for t in views if t.count_img is not None]
            count, certain = counter.read(shots) if shots else (1, False)
            seen = [t.rarity for t in views]
            rarity = max(set(seen), key=seen.count)
            if rarity not in rarities:
                continue
            finish, finish_ok = finishes.read([t.image for t in views if not t.loading and t.art == best.art])
            out.append({"row": r, "col": c, "card": best.card, "score": round(best.score, 3),
                        "art": best.art, "finish": finish, "finish_sure": finish_ok, "rarity": rarity, "count": count,
                        "card_ok": best.sure, "count_ok": certain, "image": best.image,
                        "count_img": shots[0] if shots else None})
        flag_repeats(out)
        return out


def flag_repeats(tiles):
    """The game shows one tile per art and finish, so a repeat means one of them was misread."""
    groups = {}
    for t in tiles:
        t["finish_ok"] = t["finish_sure"]
        groups.setdefault((t["card"], t["rarity"], t["art"], t["finish"]), []).append(t)
    for same in groups.values():
        if len(same) > 1:
            for t in same:
                t["finish_ok"] = False
