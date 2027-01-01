"""Tells plain, shiny and royal copies apart in the card list.

Royal cards have a bright iridescent outer border, shiny ones white lines around the art and
text box. A linear classifier looks at the brightness of those border strips.
"""
import numpy as np

FINISHES = ("basic", "shiny", "royal")
SURE = 0.25


def features(tile):
    a = tile.astype(np.float32) / 255
    q = np.stack([a.min(2), a.max(2)], 2)
    strips = [q[18:40, 0:9].mean(0), q[18:40, 44:53].mean(0), q[12:20, 8:30].mean(1),
              q[39:48, 8:45].mean(1), q[48:54, 0:9].mean(0), q[72:77, 4:32].mean(1)]
    side = a[18:54, 0:2]
    return np.concatenate([s.ravel() for s in strips] + [[side.std(0).mean(), (side.max(2) - side.min(2)).mean()]])


def train(tiles, labels, lam=0.03):
    x = np.array([features(t) for t in tiles])
    y = np.array([FINISHES.index(l) for l in labels])
    mean, scale = x.mean(0), x.std(0) + 0.02
    z = np.c_[(x - mean) / scale, np.ones(len(x))]
    a = z / np.bincount(y)[y][:, None]  # classes weigh the same
    w = np.linalg.solve(z.T @ a + lam * np.eye(z.shape[1]), a.T @ (np.eye(3)[y] * 2 - 1))
    return {"mean": mean, "scale": scale, "weights": w}


class FinishReader:
    def __init__(self, path):
        with np.load(path) as z:
            self.mean, self.scale, self.weights = z["mean"], z["scale"], z["weights"]

    def scores(self, tile):
        return np.concatenate([(features(tile) - self.mean) / self.scale, [1.0]]) @ self.weights

    def read(self, tiles):
        """Combines several views of one tile. Returns (finish, certain)."""
        full = [t for t in tiles if t.shape[0] == 77]
        if not full:
            return "basic", False
        s = np.mean([self.scores(t) for t in full], 0)
        low, high = np.sort(s)[-2:]
        return FINISHES[int(s.argmax())], bool(high - low >= SURE)
