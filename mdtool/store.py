"""The saved collection: one SQLite file, with the previous version kept as a backup."""
import csv
import io
import json
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .i18n import tr

RARITIES = ("UR", "SR")
FINISHES = ("basic", "shiny", "royal")
HEADER = ["日文名", "中文名", "英文名", "稀有度", "画", "普卡", "闪卡", "皇家", "合计", "卡片密码", "更新时间"]


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as db, db:
            # An alternate art can have another rarity than the normal card, so both form the key.
            create = ("create table if not exists {} (card integer not null, rarity text not null,"
                      " count integer not null, tiles text not null, updated text not null,"
                      " primary key (card, rarity))")
            db.execute(create.format("cards"))
            if sum(c["pk"] > 0 for c in db.execute("pragma table_info(cards)")) == 1:  # first release
                db.execute(create.format("cards_new"))
                db.execute("insert into cards_new select card, rarity, count, tiles, updated from cards")
                db.execute("drop table cards")
                db.execute("alter table cards_new rename to cards")
            db.execute("create table if not exists locks (card integer primary key)")
            # Copies by art and finish. Missing for cards saved before this existed.
            db.execute("create table if not exists copies (card integer not null, rarity text not null,"
                       " art integer not null, finish text not null, count integer not null,"
                       " primary key (card, rarity, art, finish))")
            # What the game's detail panel said, one row per finish or art. `total` is the
            # collection count at that time: the reading expires once the count changes.
            db.execute("create table if not exists free (card integer not null, rarity text not null,"
                       " slot text not null, finish text not null, count integer not null, free integer not null,"
                       " total integer not null, primary key (card, rarity, slot))")

    def _open(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    @property
    def backup(self):
        """The collection as it was before the last save."""
        return self.path.with_suffix(".db.bak")

    def save(self, items):
        """items: [{card, rarity, count, art, finish}], one per tile. Replaces what is known about
        the arts in it; everything else stays."""
        cards, copies = {}, {}
        for it in items:
            if it["rarity"] not in RARITIES:
                raise ValueError(tr("不记录 {0}", it["rarity"]))
            key = (it["card"], it["rarity"], it.get("art") or it["card"], it.get("finish") or "basic")
            copies[key] = copies.get(key, 0) + int(it["count"])
            cards.setdefault((it["card"], it["rarity"]), []).append(int(it["count"]))
        now = datetime.now().isoformat(" ", "seconds")
        shutil.copy2(self.path, self.backup)
        with closing(self._open()) as db, db:
            db.executemany("delete from copies where card = ? and rarity = ? and art = ?", {k[:3] for k in copies})
            db.executemany("insert into copies values (?,?,?,?,?)", [(*k, n) for k, n in copies.items()])
            db.executemany("insert or replace into cards select ?1, ?2, sum(count), ?3, ?4 from copies"
                           " where card = ?1 and rarity = ?2",
                           [(c, r, "+".join(map(str, n)), now) for (c, r), n in cards.items()])
        return len(cards)

    def remove(self, card, rarity, art):
        """Forgets one art of a card, or the whole card when its arts are unknown (art is None)."""
        if art is not None:
            return self.set_copies(card, rarity, art, [0, 0, 0])
        with closing(self._open()) as db, db:
            db.execute("delete from cards where card = ? and rarity = ?", (card, rarity))

    def undo(self):
        """Goes back to the collection before the last save."""
        if not self.backup.exists():
            raise ValueError(tr("没有可以撤销的保存"))
        with closing(self._open()) as db:
            db.execute("attach ? as old", (str(self.backup),))
            with db:
                for table in ("cards", "copies"):
                    db.execute(f"delete from {table}")
                    db.execute(f"insert into {table} select * from old.{table}")

    def missing(self, items):
        """What the collection has in the rarities of `items` but `items` doesn't."""
        rarities = {it["rarity"] for it in items}
        arts = {(it["card"], it["rarity"], it.get("art") or it["card"]) for it in items}
        cards = {a[:2] for a in arts}
        out = []
        for r in self.all():
            if r["rarity"] not in rarities:
                continue
            base = {"card": r["card"], "rarity": r["rarity"]}
            if not r["arts"] and (r["card"], r["rarity"]) not in cards:
                out.append({**base, "art": None, "counts": None, "count": r["count"]})
            out += [{**base, **a, "count": sum(a["counts"])} for a in r["arts"]
                    if (r["card"], r["rarity"], a["art"]) not in arts]
        return out

    def changes(self):
        """What is different from before the last save: ([{card, rarity, art, kind, before, after}], filled).

        before and after: copies per finish, or a total when the split was unknown, or None.
        filled: cards whose split became known with the same total.
        """
        if not self.backup.exists():
            return [], 0
        old, new = ({(r["card"], r["rarity"]): r for r in s.all()} for s in (Store(self.backup), self))
        out, filled = [], 0
        for key in sorted({*old, *new}, key=lambda k: (RARITIES.index(k[1]), k[0])):
            a, b = old.get(key), new.get(key)
            if a and b and not a["arts"]:
                if a["count"] != b["count"]:
                    out.append((key, key[0], a["count"], b["count"]))
                elif b["arts"]:
                    filled += 1
                continue
            split = lambda r: {} if not r else {x["art"]: x["counts"] for x in r["arts"]} or {key[0]: r["count"]}
            a, b = split(a), split(b)
            out += [(key, art, a.get(art), b.get(art)) for art in sorted({*a, *b}) if a.get(art) != b.get(art)]
        total = lambda n: sum(n) if isinstance(n, list) else n
        kind = lambda a, b: ("new" if a is None else "gone" if b is None else "more" if total(b) > total(a)
                             else "fewer" if total(b) < total(a) else "finish")
        return [{"card": k[0], "rarity": k[1], "art": art, "kind": kind(a, b), "before": a, "after": b}
                for k, art, a, b in out], filled

    def set_copies(self, card, rarity, art, counts):
        """counts: plain, shiny, royal copies of one art. The card's total follows."""
        if len(counts) != 3 or not all(isinstance(n, int) and 0 <= n <= 999 for n in counts):
            raise ValueError(tr("请按 普卡/闪卡/皇家 填三个数字，例如 3/1/0"))
        now = datetime.now().isoformat(" ", "seconds")
        with closing(self._open()) as db, db:
            db.execute("delete from copies where card = ? and rarity = ? and art = ?", (card, rarity, art))
            db.executemany("insert into copies values (?,?,?,?,?)",
                           [(card, rarity, art, f, n) for f, n in zip(FINISHES, counts) if n])
            n = db.execute("select sum(count) from copies where card = ? and rarity = ?", (card, rarity)).fetchone()[0]
            if n:
                db.execute("update cards set count = ?, updated = ? where card = ? and rarity = ?", (n, now, card, rarity))
            else:
                db.execute("delete from cards where card = ? and rarity = ?", (card, rarity))

    def locks(self):
        with closing(self._open()) as db:
            return {r["card"] for r in db.execute("select card from locks")}

    def set_lock(self, card, locked):
        with closing(self._open()) as db, db:
            db.execute("insert or ignore into locks values (?)" if locked else "delete from locks where card = ?", (card,))

    def save_free(self, card, rarity, slot, finish, count, free, fresh):
        """fresh: first reading of this card in this run, so older readings are dropped."""
        with closing(self._open()) as db, db:
            if fresh:
                db.execute("delete from free where card = ? and rarity = ?", (card, rarity))
            db.execute("insert or replace into free select card, rarity, ?, ?, ?, ?, count from cards"
                       " where card = ? and rarity = ?", (slot, finish, count, free, card, rarity))

    def set_free(self, card, rarity, free):
        """A number typed by hand; None forgets the reading."""
        with closing(self._open()) as db, db:
            db.execute("delete from free where card = ? and rarity = ?", (card, rarity))
            if free is not None:
                db.execute("insert into free select card, rarity, 'hand', 'unknown', count, min(count, ?), count"
                           " from cards where card = ? and rarity = ?", (max(0, free), card, rarity))

    def free(self):
        """{(card, rarity): {finish: [count, free]}} for readings that still fit the collection."""
        out = {}
        with closing(self._open()) as db:
            for r in db.execute("select f.* from free f join cards c on c.card = f.card and c.rarity = f.rarity"
                                " and c.count = f.total"):
                n = out.setdefault((r["card"], r["rarity"]), {}).setdefault(r["finish"], [0, 0])
                n[0] += r["count"]
                n[1] += r["free"]
        return out

    def all(self):
        """One record per card and rarity. `arts`: [{art, counts: [plain, shiny, royal]}], the
        original art first; empty when the split is unknown."""
        with closing(self._open()) as db:
            rows = [dict(r) for r in db.execute("select card, rarity, count, updated from cards")]
            arts = {}
            for r in db.execute("select * from copies"):
                split = arts.setdefault((r["card"], r["rarity"]), {}).setdefault(r["art"], [0, 0, 0])
                split[FINISHES.index(r["finish"])] = r["count"]
        for r in rows:
            found = arts.get((r["card"], r["rarity"]), {})
            r["arts"] = [{"art": a, "counts": found[a]} for a in sorted(found, key=lambda a: (a != r["card"], a))]
        return sorted(rows, key=lambda r: (RARITIES.index(r["rarity"]), r["card"]))

    def table(self, library):
        for r in self.all():
            n = library.names(r["card"])
            head, tail = [n["ja"], n["cn"], n["en"], r["rarity"]], [f"{r['card']:08d}", r["updated"]]
            if not r["arts"]:
                yield [*head, tr("未区分"), "", "", "", r["count"], *tail]
            for a in r["arts"]:
                label = {"normal": tr("原画"), "over": tr("超框"), "alt": tr("异画")}[library.art_kind(r["card"], a["art"])]
                yield [*head, label, *a["counts"], sum(a["counts"]), *tail]

    def export_csv(self, library):
        out = io.StringIO(newline="")
        w = csv.writer(out)
        w.writerow([tr(h) for h in HEADER])
        w.writerows(self.table(library))
        return out.getvalue().encode("utf-8-sig")

    def export_md(self, library):
        cell = lambda v: str(v).replace("\\", "\\\\").replace("|", "\\|")
        row = lambda vs: "| " + " | ".join(map(cell, vs)) + " |\n"
        head = [tr(h) for h in HEADER]
        return (row(head) + row(["---"] * len(head)) + "".join(map(row, self.table(library)))).encode()

    def export_json(self, library):
        """For other programs: the keys are the same in every language."""
        cards = [{"card": r["card"], "name": {k: library.names(r["card"])[k] for k in ("ja", "cn", "en")},
                  "rarity": r["rarity"], "count": r["count"], "updated": r["updated"],
                  "arts": [{"art": a["art"], "kind": library.art_kind(r["card"], a["art"]),
                            **dict(zip(FINISHES, a["counts"]))} for a in r["arts"]]} for r in self.all()]
        return json.dumps({"cards": cards}, ensure_ascii=False, indent=1).encode()
