"""Card usage from masterduelmeta.com, and what it means for dismantling.

Only runs when asked. The requests contain no data about the user or the collection.
"""
import gzip
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .i18n import tr

API = "https://www.masterduelmeta.com/api/v1/"
DAYS, RECENT_DAYS = 90, 30
NEW_DAYS = 60
RARE = 0.5  # percent of decks
PAGE = 3000
CP = {"basic": 10, "unknown": 10, "shiny": 15, "royal": 30}
COUNTED = ("surplus", "unused", "over")  # reasons that are recommendations
MIN_DECKS = 500


def _get(path, **query):
    url = API + path + "?" + urllib.parse.urlencode(query, safe="[]$:,")
    req = urllib.request.Request(url, headers={"User-Agent": "mdtool", "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
    except urllib.error.HTTPError as e:
        raise ValueError(tr("MDM 拒绝了请求（{0}），请过一会儿再试", e.code)) from e
    except OSError as e:
        raise ValueError(tr("连不上 MDM：{0}", e)) from e
    time.sleep(0.3)
    return json.loads(body)


def _pages(path, **query):
    page = 1
    while True:
        rows = _get(path, limit=PAGE, page=page, **query)
        yield from rows
        if len(rows) < PAGE:
            return
        page += 1


def _when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def fetch(progress=lambda text: None):
    now = datetime.now(timezone.utc)
    cards, decks = {}, {}
    for rarity in ("UR", "SR", "R", "N"):
        progress(tr("下载 {0} 卡片资料…", rarity))
        for c in _pages("cards", rarity=rarity, sort="_id", fields="_id,name,konamiID,rarity,banStatus,release,alternateArt"):
            cards[c["_id"]] = c
    progress(tr("下载上位卡组…"))
    since = (now - timedelta(days=DAYS)).strftime("%Y-%m-%d")
    for d in _pages("top-decks", **{"created[$gte]": since}, sort="-created", fields="_id,created,main,extra,deckType"):
        decks[d["_id"]] = d
        if len(decks) % 1000 == 0:
            progress(tr("下载上位卡组…{0} 副", len(decks)))
    stats = _get("card-stats", sort="-date", limit=1)  # one object, not a list, when limit is 1
    stats = stats[0] if isinstance(stats, list) and stats else stats or None
    return list(cards.values()), list(decks.values()), stats


def summarise(cards, decks, stats, library, now=None):
    """Turns raw MDM data into one record per card, keyed by the library's card id."""
    now = now or datetime.now(timezone.utc)
    if len(decks) < MIN_DECKS:
        raise ValueError(tr("MDM 只返回了 {0} 副卡组，样本太少，没有更新", len(decks)))
    by_name = {}
    for i, n in library.en.items():
        by_name.setdefault(n.lower(), library.canon.get(i, i))
    key, out = {}, {}
    for c in cards:
        number = str(c.get("konamiID") or "")
        card = library.canon.get(int(number)) if number.isdigit() else None
        card = card or by_name.get(c["name"].lower())
        if card is None:
            continue
        key[c["_id"]] = card
        m = out.setdefault(card, {"rarity": c["rarity"], "ban": c.get("banStatus"), "release": c.get("release"),
                                  "alts": [], "recent": 0.0, "rate": 0.0, "max": 0, "types": [], "official": None})
        if c.get("alternateArt"):
            m["alts"].append(c["rarity"])
        else:
            m["rarity"] = c["rarity"]  # the normal card decides; alternate arts can be rarer
        m["release"] = min(filter(None, (m["release"], c.get("release"))), default=None)
        m["ban"] = m["ban"] or c.get("banStatus")
    used, recent, most, types = Counter(), Counter(), Counter(), defaultdict(Counter)
    edge, n_recent = now - timedelta(days=RECENT_DAYS), 0
    for d in decks:
        amount = Counter()
        for part in ("main", "extra"):
            for c in d.get(part) or []:
                card = key.get((c.get("card") or {}).get("_id"))
                if card is not None:
                    amount[card] += c["amount"]
        is_recent = _when(d["created"]) >= edge
        n_recent += is_recent
        for card, n in amount.items():
            used[card] += 1
            recent[card] += is_recent
            most[card] = max(most[card], n)
            types[card][(d.get("deckType") or {}).get("name", "?")] += 1
    for card, n in used.items():
        out[card].update(rate=round(n / len(decks) * 100, 3), max=min(most[card], 3),
                         recent=round(recent[card] / max(n_recent, 1) * 100, 3),
                         types=[t for t, _ in types[card].most_common(3)])
    for c in (stats or {}).get("cards", []):
        card = key.get((c.get("card") or {}).get("_id"))
        if card is not None and c.get("usageRate") is not None:
            out[card]["official"] = c["usageRate"]
    dates = sorted(d["created"] for d in decks)
    return {"synced": now.isoformat(), "decks": len(decks), "recent_decks": n_recent, "from": dates[0], "to": dates[-1],
            "official_date": (stats or {}).get("date"), "cards": out}


def save(meta, path):
    Path(path).write_text(json.dumps(meta, ensure_ascii=False), "utf-8")


def load(path):
    if not Path(path).exists():
        return None
    meta = json.loads(Path(path).read_text("utf-8"))
    meta["cards"] = {int(k): v for k, v in meta["cards"].items()}
    return meta


def _take(pool, n):
    """Uses up to n dismantlable copies, plain ones first. Returns (copies, dust)."""
    got = dust = 0
    for finish in ("basic", "unknown", "shiny", "royal"):
        k = min(n - got, pool.get(finish, 0))
        pool[finish] = pool.get(finish, 0) - k
        got, dust = got + k, dust + k * CP[finish]
    return got, dust


def advise(owned, meta, locks, rarity, free=None):
    """One row per (card, reason). A card can appear twice: copies above three, then the rest.

    surplus  more than three copies; a deck can never use them
    unused   in no top deck during the whole period
    over     more copies than any top deck plays
    rare     played, but in very few decks; for information only
    variant  owned in another rarity than the normal card, so likely an alternate art
    new      released recently; too early to judge
    unknown  not found in the MDM data

    free: see Store.free(). Sets `checked`, and `can`/`dust`: what the game lets you dismantle.
    """
    total = Counter()
    for r in owned:
        total[r["card"]] += r["count"]
    now, rows = _when(meta["synced"]), []
    for r in owned:
        if r["rarity"] != rarity:
            continue
        card, n = r["card"], r["count"]
        m = meta["cards"].get(card)
        base = {"card": card, "count": n, "total": total[card], "arts": r.get("arts", []), "locked": card in locks,
                **{k: (m or {}).get(k) for k in ("rate", "recent", "max", "ban", "official")},
                "types": (m or {}).get("types", []), 
                # Exact when the arts are known, otherwise whether such an art exists at all.
                "alt": any(a["art"] != card for a in r["arts"]) if r.get("arts")
                else rarity in (m or {}).get("alts", [])}
        seen = (free or {}).get((card, rarity))
        pool = {f: k for f, (_, k) in (seen or {}).items()}
        base["checked"] = bool(seen) and sum(c for c, _ in seen.values()) >= n
        base["free"] = sum(pool.values()) if seen else None
        base["finishes"] = seen or {}

        def add(reason, cut):
            if cut > 0:
                can, dust = _take(pool, cut)
                rows.append({**base, "reason": reason, "cut": cut, "can": can, "dust": dust})

        if m is None:
            add("unknown", n)
            continue
        if m["rarity"] != rarity:
            add("variant", n)
            continue
        above = min(n, max(0, total[card] - 3))
        add("surplus", above)
        rest = n - above
        if m["rate"] == 0:
            fresh = m["release"] and now - _when(m["release"]) < timedelta(days=NEW_DAYS)
            add("new" if fresh else "unused", rest)
            continue
        over = min(rest, max(0, min(total[card], 3) - m["max"]))
        add("over", over)
        if m["rate"] < RARE:
            add("rare", rest - over)
    order = ("surplus", "unused", "over", "rare", "variant", "new", "unknown")
    rows.sort(key=lambda x: (order.index(x["reason"]), 0 if x["can"] else 2 if x["checked"] else 1, x["rate"] or 0, -x["cut"], x["card"]))
    return rows
