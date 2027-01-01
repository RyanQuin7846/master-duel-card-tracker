"""Card art index and names, from a YGOPro folder (read-only) or our own download, which has the same layout."""
import json
import os
import sqlite3
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from .i18n import tr

INDEX_VERSION = 1
_SIZE = (40, 58)
_ROWS, _COLS = slice(10, 42), slice(4, 36)  # art area: skips the rarity badge and count box


def describe(bgr):
    a = cv2.resize(bgr.astype(np.float32), _SIZE, interpolation=cv2.INTER_AREA)
    a = cv2.GaussianBlur(a, (0, 0), 0.7)[_ROWS, _COLS]
    a = a - a.mean((0, 1))
    a /= a.std((0, 1)) + 6
    v = a.ravel()
    return v / max(float(np.linalg.norm(v)), 1e-6)


def spills(picture, original):
    """Whether a picture is drawn over the card frame ("overframe"), judged by the strips left and right of the art."""
    def edge(img):
        a = cv2.resize(img, (177, 254), interpolation=cv2.INTER_AREA).astype(np.float32)
        return np.concatenate([a[50:175, 3:14], a[50:175, -14:-3]], 1)
    a, b = edge(picture), edge(original)
    # A frame of another colour differs too, but is as even as the original's.
    return bool(np.abs(a - b).mean() > 20 and a.std(0).mean() > 20)


def _names(root, lang, with_alias=False):
    path = Path(root) / "cdb" / f"cards-{lang}.cdb"
    if not path.exists() and lang in ("ja-JP", "zh-CN"):
        path = Path(root) / "cards.cdb"  # classic YGOPro: one database, usually Chinese
    if not path.exists():
        return ({}, {}) if with_alias else {}
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        names = dict(db.execute("select id, name from texts"))
        return (names, dict(db.execute("select id, alias from datas"))) if with_alias else names
    finally:
        db.close()


def check_root(root):
    root = Path(root)
    if not (root / "cdb" / "cards-ja-JP.cdb").exists() and not (root / "cards.cdb").exists():
        raise ValueError(tr("这里没有卡片数据库（cdb 文件夹或 cards.cdb），请选择 YGOPro 的安装文件夹"))
    if not (root / "pics").is_dir():
        raise ValueError(tr("找不到 pics 卡图文件夹"))


class Library:
    def __init__(self, root, cache):
        self.root = Path(root)
        check_root(root)
        self.ja, alias = _names(root, "ja-JP", True)
        self.cn = _names(root, "zh-CN")
        self.en = _names(root, "en-US")
        # Alternate arts share the original's name. Different-name aliases are separate cards.
        self.canon = {i: a if a and self.ja.get(a) == n else i
                      for i, n in self.ja.items() for a in [alias.get(i, 0)]}
        self.ids, self.vectors = self._index(Path(cache))
        self.keys = np.array([self.canon[int(i)] for i in self.ids])
        self.arts = self._distinct_arts()
        self.overframe = self._overframe(Path(cache).with_name("overframe.json"))

    def _index(self, cache):
        pics = self.root / "pics"
        files = sorted(f for f in os.listdir(pics) if f.endswith((".webp", ".jpg", ".png"))
                       and f.rsplit(".", 1)[0].isdigit() and int(f.rsplit(".", 1)[0]) in self.ja)
        self.stamp = stamp = f"{INDEX_VERSION}|{pics.resolve()}|{len(files)}|{pics.stat().st_mtime_ns}"
        if cache.exists():
            with np.load(cache) as z:
                if str(z["stamp"]) == stamp:
                    return z["ids"], z["vectors"].astype(np.float32)

        def load(name):
            img = self._load(pics / name)
            return None if img is None else describe(img)

        with ThreadPoolExecutor(8) as pool:
            vectors = list(pool.map(load, files))
        good = [(int(f.rsplit(".", 1)[0]), v) for f, v in zip(files, vectors) if v is not None]
        if not good:
            raise ValueError(tr("pics 文件夹里没有可用的卡图"))
        ids = np.array([i for i, _ in good])
        mat = np.array([v for _, v in good], np.float32)
        cache.parent.mkdir(parents=True, exist_ok=True)
        np.savez(cache, ids=ids, vectors=mat.astype(np.float16), stamp=stamp)
        return ids, mat

    @staticmethod
    def _load(path):
        return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)

    def _overframe(self, cache):
        """Art ids drawn over the frame. Kept in a file, as it needs a second look at some pictures."""
        try:
            saved = json.loads(cache.read_text("utf-8"))
            if saved["stamp"] == self.stamp:
                return set(saved["arts"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

        def check(pair):
            files = [self.picture(i) for i in pair]
            images = [self._load(f) for f in files if f]
            return len(images) == 2 and all(i is not None for i in images) and spills(*images)

        pairs = sorted({(int(a), int(k)) for a, k in zip(self.arts, self.keys) if a != k})
        with ThreadPoolExecutor(8) as pool:
            arts = [a for (a, _), over in zip(pairs, pool.map(check, pairs)) if over]
        cache.write_text(json.dumps({"stamp": self.stamp, "arts": arts}), "utf-8")
        return set(arts)

    def art_kind(self, card, art):
        return "normal" if art == card else "over" if art in self.overframe else "alt"

    def _distinct_arts(self):
        """Art id per picture. The original art has the card's own id; scans of one art share it."""
        arts = self.ids.astype(int).copy()
        groups = {}
        for i, k in enumerate(self.keys):
            groups.setdefault(int(k), []).append(i)
        for key, members in groups.items():
            members.sort(key=lambda i: (int(self.ids[i]) != key, int(self.ids[i])))
            for n, i in enumerate(members):
                for j in members[:n]:
                    if float(self.vectors[i] @ self.vectors[j]) > 0.95:
                        arts[i] = arts[j]
                        break
        return arts

    def match(self, variants):
        """variants: (tiles, shifts, dims). Returns [(card, score, margin over the next card, art)]."""
        n, k, d = variants.shape
        scores = (variants.reshape(-1, d) @ self.vectors.T).reshape(n, k, -1).max(1)
        out = []
        for s in scores:
            best = int(s.argmax())
            key = int(self.keys[best])
            rival = float(s[self.keys != key].max())
            out.append((key, float(s[best]), float(s[best]) - rival, int(self.arts[best])))
        return out

    def names(self, card):
        return {"ja": self.ja.get(card, ""), "cn": self.cn.get(card, ""), "en": self.en.get(card, "")}

    def picture(self, card):
        for ext in ("webp", "jpg", "png"):
            p = self.root / "pics" / f"{int(card)}.{ext}"
            if p.exists():
                return p
        return None

    def search(self, text, limit=20):
        norm = lambda s: unicodedata.normalize("NFKC", s).lower().replace(" ", "")
        q = norm(text)
        if not q:
            return []
        hits = [i for i, n in self.ja.items() if self.canon[i] == i and
                any(q in norm(x) for x in (n, self.cn.get(i, ""), self.en.get(i, ""), str(i)))]
        hits.sort(key=lambda i: len(self.ja[i]))
        return [{"card": i, **self.names(i)} for i in hits[:limit]]
