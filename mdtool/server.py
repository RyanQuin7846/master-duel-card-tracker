"""Local web interface. Listens on 127.0.0.1 only."""
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2

from . import __version__, cards, i18n, meta
from .autoscroll import POINTER, AutoScroller, WindowsMouse
from .capture import Recorder
from .check import CardClicker, PanelWatcher, StopCheck
from .finish import FINISHES, FinishReader
from .i18n import tr
from .library import Library
from .panel import PanelReader
from .paths import MODELS, STATIC, data_dir, find_ygopro
from .stitch import Scan, flag_repeats
from .store import RARITIES, Store
from .vision import Counter, read_frame

META_AGE = timedelta(days=7)  # older card usage is fetched again when the advice is opened
BROKEN_OFF = {"stuck", "no_move", "error", "deck_changed", "left_list", "bad_shape"}  # not saved without a look
ONLINE = "download"  # in config.json: use the downloaded cards, wherever the folder is now


class App:
    def __init__(self, data=None):
        self.data = Path(data or data_dir())
        self.pick_folder = self.focus_game = None  # set by the desktop window
        self.data.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.store = Store(self.data / "collection.db")
        # digits_user.npz, used up to 0.8.1, holds wrong answers and is ignored.
        self.counter = Counter(MODELS / "digits.npz", self.data / "digits_learned.npz")
        self.finishes = FinishReader(MODELS / "finish.npz")
        self.panels = PanelReader(MODELS / "panel_digits.npz")
        self.check = None  # progress of the running or last dismantle check
        self.library, self.library_error, self.loading = None, "", False
        self.recorder, self.scan, self.review = None, None, None
        self.cards_dir = self.data / "cards"
        self.fetching, self.fetch_error, self._cancel = None, "", threading.Event()
        self._loaded, self._tried_sync = None, False  # release the library was built from; once per run
        self.card_check, self.card_error = "", ""  # "", checking, current, new, error
        self.meta, self.syncing, self.sync_text = meta.load(self.data / "meta.json"), False, ""
        self.config = {}
        if (self.data / "config.json").exists():
            self.config = json.loads((self.data / "config.json").read_text("utf-8"))
        self.whole = True  # whether the recording went through the list to its end
        self.broken = False  # whether it stopped because something went wrong
        self.last = None
        if (self.data / "last_save.json").exists() and self.store.backup.exists():
            self.last = json.loads((self.data / "last_save.json").read_text("utf-8"))
        self.language_changed = lambda: None  # the desktop window renames itself
        lang = self.config.get("language")
        i18n.use(lang if lang in i18n.LANGUAGES else i18n.system())

    def open_cards(self, search=find_ygopro):
        """At start: the source used last, else an installed YGOPro, else download."""
        root = self.config.get("ygopro3")
        if root == ONLINE or not root:
            root = str(self.cards_dir) if cards.ready(self.cards_dir) else "" if root else search()
        if root:
            self.loading = True
            self.load_library(root)
            if self.auto_update and self._online():
                self.check_cards()
        else:
            self.fetch_cards()

    @property
    def auto_update(self):
        return self.config.get("auto_update", True)

    def set_auto_update(self, on):
        with self.lock:
            self.config["auto_update"] = on
            self._save_config()

    def set_language(self, lang):
        with self.lock:
            i18n.use(lang)
            self.config["language"] = lang
            self._save_config()
        self.language_changed()

    def _save_config(self):
        (self.data / "config.json").write_text(json.dumps(self.config, ensure_ascii=False), "utf-8")

    def _online(self):
        return bool(self.library) and self.library.root == self.cards_dir

    def check_cards(self):
        """Only asks whether something newer exists."""
        with self.lock:
            if self.card_check == "checking" or self.fetching or not self._online():
                return
            self.card_check, self.card_error = "checking", ""
        threading.Thread(target=self._check_cards, daemon=True).start()

    def _check_cards(self):
        try:
            self.card_check = "new" if cards.newer(self.cards_dir) else "current"
        except Exception as e:
            self.card_check, self.card_error = "error", str(e)

    def update_all(self):
        """Cards first: usage of a card that is not known yet would be dropped."""
        with self.lock:
            if self.fetching or self.syncing or self.loading:
                raise ValueError(tr("正在更新，请稍等"))
            self._idle()
            if not self.library:
                raise ValueError(tr("请先准备好卡片数据"))
            if self._online():
                return self.fetch_cards(then=self.sync)
            self.loading = True
        root = str(self.library.root)
        threading.Thread(target=lambda: (self.load_library(root), self.sync()), daemon=True).start()

    def _idle(self):
        if self.recorder or self.review:
            raise ValueError(tr("请先停止录制，并保存或丢弃识别结果"))

    def fetch_cards(self, then=None):
        with self.lock:
            if self.fetching:
                return
            self._idle()
            self.fetching, self.fetch_error = {"phase": "download", "done": 0, "total": 0}, ""
            self._cancel.clear()
        threading.Thread(target=self._fetch, args=(then,), daemon=True).start()

    def _fetch(self, then=None):
        try:
            cards.download(self.cards_dir, lambda p, d, n: self.fetching.update(phase=p, done=d, total=n), self._cancel)
            if not self._online() or self._loaded != cards.release(self.cards_dir):
                self.fetching.update(phase="index")
                self.load_library(str(self.cards_dir))
            self.card_check, self.card_error = "current", ""
        except cards.Cancelled:
            self.fetch_error, then = tr("已暂停，下次会从这里继续"), None
        except Exception as e:
            self.fetch_error = str(e)
        finally:
            self.fetching = None
        if then and self.library:
            then()

    def stop_fetch(self):
        self._cancel.set()

    def load_library(self, root):
        with self.lock:
            self._idle()
            self.loading, self.library_error = True, ""
        try:
            library = Library(root, self.data / "index.npz")
            with self.lock:
                self.library, self._loaded = library, cards.release(root)
                self.config["ygopro3"] = ONLINE if Path(root) == self.cards_dir else str(root)
                self._save_config()
        except Exception as e:
            self.library_error = str(e)
        finally:
            self.loading = False

    def start(self, source=None, auto=False, confirm=False):
        with self.lock:
            if not self.library:
                raise ValueError(tr("请先准备好卡片数据"))
            if self.recorder and self.recorder.is_alive():
                raise ValueError(tr("已经在录制"))
            if self.review:
                raise ValueError(tr("还有未保存的识别结果，请先保存或丢弃"))
            self.scan, self.confirmed = Scan(), {}
            self.recorder = Recorder(self._frame, source, auto, visitor=self._visitor if confirm else None)
            self.recorder.start()

    def _frame(self, img):
        rows = read_frame(img, self.library)
        with self.lock:
            placed = self.scan.add(rows)
            return {"rows": len(rows), "placed": placed, "pos": self.scan.last,
                    "loading": any(t and t.loading for row in rows for t in row),
                    "tiles": self._keyed(rows, self.scan),
                    "wanted": any(t and t.rarity in RARITIES for row in rows for t in row)}

    @staticmethod
    def _keyed(rows, scan):
        """Tiles with a place in the list that stays the same when rows are added above."""
        top = scan.last - scan.origin
        return [((top + k, c), t) for k, row in enumerate(rows) for c, t in enumerate(row) if t]

    def start_check(self, rarity, auto, redo=False):
        with self.lock:
            if not self.library:
                raise ValueError(tr("请先准备好卡片数据"))
            if self.recorder and self.recorder.is_alive():
                raise ValueError(tr("正在录制或核对，请先停止"))
            rows = self.advice(rarity)["items"]
            todo = {r["card"] for r in rows if r["reason"] in meta.COUNTED and not r["locked"]
                    and (redo or not r["checked"])}
            if auto and not todo:
                raise ValueError(tr("没有需要核对的卡"))
            self.check = {"rarity": rarity, "auto": auto, "total": len(todo), "cards": set(), "last": None, "unread": []}
            job = (lambda *io: self._click_through(todo, rarity, *io)) if auto else self._watch
            self.recorder = Recorder(None, job=job)
            self.recorder.start()

    def _read_panel(self, img):
        return self.panels.read(img, self.library)

    def _save_free(self, panel, rarity, slot):
        with self.lock:
            key = (panel.card, rarity)
            self.store.save_free(panel.card, rarity, slot, panel.finish, panel.count, panel.free,
                                 fresh=key not in self.check["cards"])
            self.check["cards"].add(key)
            self.check["last"] = {"card": panel.card, "finish": panel.finish, "count": panel.count, "free": panel.free,
                                  **self.library.names(panel.card)}

    def _watch(self, grab, wait, set_status):
        return PanelWatcher(grab, self._read_panel, self._save_free, wait, set_status).run()

    def _click_through(self, todo, rarity, grab, wait, set_status, mouse=None, clock=time.monotonic):
        scan, mouse = Scan(), mouse or WindowsMouse()
        clicker = CardClicker(grab, mouse, self._read_panel, lambda t: t.sure and t.rarity == rarity and t.card in todo,
                              self._save_free, wait, clock)
        self.check["unread"] = clicker.unread

        def on_frame(img):
            rows = read_frame(img, self.library)
            placed = scan.add(rows)
            return {"rows": len(rows), "placed": placed, "pos": scan.last,
                    "loading": any(t and t.loading for row in rows for t in row),
                    "tiles": self._keyed(rows, scan)}

        try:
            return AutoScroller(grab, mouse, on_frame, wait, set_status, clock, clicker.visit).run()
        except StopCheck as e:
            return str(e)

    def stop(self):
        recorder = self.recorder
        if recorder:
            recorder.stop()
        with self.lock:
            self.recorder = None
            if recorder and recorder.job:
                return {"found": 0, "saved": False}
            if self.scan and not self.review:
                self.review = self._confirm(self.scan.results(self.counter, self.finishes))
                # An automatic recording that was cut short can't tell which cards are gone.
                self.whole = not (recorder and recorder.auto and recorder.status not in ("finished", "past"))
                self.broken = bool(recorder and recorder.status in BROKEN_OFF)
                clear = not self.warnings() and all(t["card_ok"] and t["count_ok"] and t["finish_ok"] for t in self.review)
                if self.review and clear:
                    found = len(self.review)
                    self.save()
                    return {"found": found, "saved": True}
            return {"found": len(self.review or []), "saved": False}

    def _over(self, t):
        return self.library.art_kind(t["card"], t["art"]) == "over"

    def _confirm(self, tiles):
        """Puts in what the detail panel said about the cards that were clicked. Drops cards not owned."""
        out = []
        for t in tiles:
            p = self.confirmed.get((t["row"] - self.scan.origin, t["col"]))
            if p and not t["card_ok"]:
                t.update(card=p.card, art=p.art or p.card, card_ok=True)
            if p and p.card == t["card"]:
                if not p.count:
                    continue
                t.update(finish=p.finish, finish_sure=True, count=p.count, count_ok=True)
            elif self._over(t):  # the art covers the border that tells the finish
                t.update(finish="basic", finish_sure=False)
            out.append(t)
        flag_repeats(out)
        return out

    def _unclear(self, tiles, end):
        """The tiles on screen whose card, count or finish is unclear after all views so far. A count that
        the edge of the list hides shows up after the next scroll, except at the end."""
        with self.lock:
            unclear = {(t["row"] - self.scan.origin, t["col"])
                       for t in self.scan.results(self.counter, self.finishes, only={k for k, _ in tiles})
                       if not t["card_ok"] or not t["finish_ok"] or self._over(t) or
                       not t["count_ok"] and (end or t["count_img"] is not None)}
        return [(k, t) for k, t in tiles if k in unclear]

    def _visitor(self, grab, mouse, wait, clock=time.monotonic):
        """Clicks doubtful cards while recording. They stay for the review when clicking doesn't work."""
        def save(panel, rarity, slot):
            self.confirmed[tuple(map(int, slot.split(",")))] = panel

        clicker, working = CardClicker(grab, mouse, self._read_panel, lambda t: True, save, wait, clock), True

        def visit(tiles, end=False):
            nonlocal working
            if working:
                try:
                    return clicker.visit(self._unclear(tiles, end))
                except StopCheck as e:
                    if str(e) != "click_failed":
                        raise
                    working = False
                    mouse.place(POINTER)
            return True
        return visit

    def warnings(self):
        out = []
        if self.review and self.broken:
            out.append(tr("录制中途停下了，后面的卡可能没录到。"))
        if self.scan and self.scan.lost:
            out.append(tr("最后看到的画面和前面接不上，可能漏了几行。"))
        if self.review:
            filled = {(r, c) for r, c, _ in self.scan.tiles()}
            last = max(r for r, _ in filled)
            holes = sum((r, c) not in filled for r in range(last) for c in range(6))
            if holes:
                out.append(tr("列表中间有 {0} 格没有读到。", holes))
        return out

    def _card_date(self):
        if self._online():
            return self._loaded[1]
        root = self.library.root
        files = [*(root / "cdb").glob("*.cdb"), root / "cards.cdb"]
        times = [f.stat().st_mtime for f in files if f.exists()]
        return datetime.fromtimestamp(max(times), timezone.utc).isoformat() if times else ""

    def _meta_old(self, now=None):
        now = now or datetime.now(timezone.utc)
        return not self.meta or now - datetime.fromisoformat(self.meta["synced"]) > META_AGE

    def state(self):
        with self.lock:
            rec, scan = self.recorder, self.scan
            tiles = scan.tiles() if scan and not self.review else []
            recent = [{"card": v[0].card, **self.library.names(v[0].card)} for _, _, v in tiles[-6:] if v[0].sure]
            return {"version": __version__, "can_pick": bool(self.pick_folder),
                    "library": self.library and {"cards": len(self.library.ids), "root": str(self.library.root),
                                                "online": self._online(), "date": self._card_date()},
                    "fetching": self.fetching, "fetch_error": self.fetch_error,
                    "auto_update": self.auto_update, "card_check": self.card_check, "card_error": self.card_error,
                    "usage": {"syncing": self.syncing, "text": self.sync_text, "old": self._meta_old(),
                              "meta": self.meta and {k: v for k, v in self.meta.items() if k != "cards"}},
                    "loading": self.loading, "library_error": self.library_error,
                    "suggested": "" if self.config.get("ygopro3") == ONLINE else self.config.get("ygopro3", ""),
                    "checking": bool(rec and rec.job),
                    "check": self.check and {**self.check, "cards": len(self.check["cards"]),
                                             "unread": len(self.check["unread"])},
                    "recording": bool(rec), "status": rec.status if rec else "idle",
                    "error": rec.error if rec else "", "lost": bool(rec and scan and scan.lost),
                    "tiles": len(tiles), "rows": len(scan.rows) if scan and not self.review else 0,
                    "recent": recent, "review": len(self.review) if self.review else 0,
                    "missing": len(self.last["missing"]) if self.last else 0}

    def review_list(self):
        with self.lock:
            return {"warnings": self.warnings(), "items": [
                {"i": i, **{k: t[k] for k in ("row", "col", "card", "score", "rarity", "count", "card_ok", "count_ok", "art", "finish", "finish_ok")},
                 "has_count": t["count_img"] is not None, "kind": self.library.art_kind(t["card"], t["art"]), **self.library.names(t["card"])}
                for i, t in enumerate(self.review or [])]}

    def edit(self, i, card=None, count=None, finish=None):
        with self.lock:
            if not self.review or not 0 <= i < len(self.review):
                raise ValueError(tr("找不到这一格"))
            t = self.review[i]
            if card is not None:
                if card not in self.library.ja:
                    raise ValueError(tr("没有这张卡"))
                card = self.library.canon[card]
                if card != t["card"]:
                    t["art"] = card
                t["card"], t["card_ok"] = card, True
            if finish is not None:
                if finish not in FINISHES:
                    raise ValueError(tr("未知加工"))
                t["finish"], t["finish_ok"] = finish, True
            if count is not None:
                if not 1 <= count <= 999:
                    raise ValueError(tr("张数应在 1 到 999 之间"))
                t.setdefault("count_read", (t["count"], t["count_ok"]))
                t["count"], t["count_ok"] = count, True

    def save(self):
        with self.lock:
            if not self.review:
                raise ValueError(tr("没有可保存的结果"))
            n = self.store.save(self.review)
            for t in self.review:  # only now are the numbers final
                if t.get("count_read", (t["count"], True)) != (t["count"], True) and t["count_img"] is not None:
                    self.counter.learn(t["count_img"], t["count"])
            self._set_last({"time": datetime.now().isoformat(" ", "seconds"), "cards": n, "whole": self.whole,
                            "missing": self.store.missing(self.review) if self.whole else []})
            self.review = self.scan = None

    def _set_last(self, last):
        self.last = last
        (self.data / "last_save.json").write_text(json.dumps(last), "utf-8")

    def last_save(self):
        """The result page: what the last save changed and what it didn't find."""
        with self.lock:
            if not self.last:
                return None
            changes, filled = self.store.changes()
            return {**self.last, "filled": filled, "changes": [self._shown(c) for c in changes],
                    "missing": [self._shown(m) for m in self.last["missing"]]}

    def _shown(self, r):
        return {**r, "kind_art": self.library.art_kind(r["card"], r["art"] or r["card"]), **self.library.names(r["card"])}

    def drop_missing(self, picked):
        """Removes the picked entries of the missing list from the collection; the others stay for good."""
        with self.lock:
            if not self.last:
                raise ValueError(tr("没有可保存的结果"))
            for i in picked:
                m = self.last["missing"][int(i)]
                self.store.remove(m["card"], m["rarity"], m["art"])
            self._set_last({**self.last, "missing": []})

    def undo(self):
        with self.lock:
            if not self.last:
                raise ValueError(tr("没有可以撤销的保存"))
            self.store.undo()
            self._set_last(None)

    def discard(self):
        with self.lock:
            self.review = self.scan = None

    def sync(self):
        with self.lock:
            if self.syncing:
                return
            if not self.library:
                raise ValueError(tr("请先准备好卡片数据"))
            self.syncing, self.sync_text = True, tr("开始同步…")
        threading.Thread(target=self._sync, daemon=True).start()

    def auto_sync(self):
        """When the advice is opened. Tries once per run, so a broken site is not asked again and again."""
        if self.auto_update and self.library and not self._tried_sync and self._meta_old():
            self._tried_sync = True
            self.sync()

    def _sync(self):
        try:
            fresh = meta.summarise(*meta.fetch(lambda t: setattr(self, "sync_text", t)), self.library)
            meta.save(fresh, self.data / "meta.json")
            self.meta, self.sync_text = fresh, ""
        except Exception as e:  # keep the previous data and show why
            self.sync_text = tr("同步失败：{0}", e)
        finally:
            self.syncing = False

    def advice(self, rarity):
        if rarity not in RARITIES:
            raise ValueError(tr("未知稀有度"))
        out = {"syncing": self.syncing, "text": self.sync_text, "old": self._meta_old(), "meta": None, "items": []}
        if self.meta:
            out["meta"] = {k: v for k, v in self.meta.items() if k != "cards"}
            rows = meta.advise(self.store.all(), self.meta, self.store.locks(), rarity, self.store.free())
            out["items"] = [self._named(r) for r in rows]
        return out

    def collection(self):
        return [self._named(r) for r in self.store.all()]

    def _named(self, r):
        for a in r["arts"]:
            a["kind"] = self.library.art_kind(r["card"], a["art"])
        return {**r, **self.library.names(r["card"])}


def page():
    """The page with the texts of the current language built in."""
    lang = i18n.current()
    texts = json.dumps(i18n.table(), ensure_ascii=False).replace("</", "<\\/")
    return ((STATIC / "index.html").read_text("utf-8").replace('lang="zh-CN"', f'lang="{i18n.LANGUAGES[lang]}"', 1)
            .replace("/*TEXTS*/{}", texts, 1)).encode()


class Handler(BaseHTTPRequestHandler):
    app: App = None

    def log_message(self, *args):
        pass

    def _send(self, body, kind="application/json; charset=utf-8", code=200, headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _local(self):
        """Blocks other websites from driving this server through the user's browser."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (not origin or origin.removeprefix("http://") in hosts)

    def _run(self, work):
        if not self._local():
            return self._send({"error": "forbidden"}, code=403)
        try:
            work()
        except (ValueError, KeyError, TypeError) as e:
            self._send({"error": str(e)}, code=400)

    def do_GET(self):
        self._run(self._get)

    def do_POST(self):
        self._run(self._post)

    def _png(self, img):
        if img is None:
            return self._send(b"", "text/plain", 404)
        self._send(cv2.imencode(".png", img)[1].tobytes(), "image/png", headers=[("Cache-Control", "no-store")])

    def _get(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        app, parts = self.app, url.path.strip("/").split("/")
        if url.path == "/":
            return self._send(page(), "text/html; charset=utf-8")
        if url.path == "/api/state":
            return self._send(app.state())
        if app.library is None:
            raise ValueError(tr("请先准备好卡片数据"))
        if url.path == "/api/review":
            return self._send(app.review_list())
        if url.path == "/api/last":
            return self._send(app.last_save())
        if url.path == "/api/collection":
            return self._send(app.collection())
        if url.path == "/api/advice":
            return self._send(app.advice(q.get("rarity", "UR")))
        if url.path == "/api/search":
            return self._send(app.library.search(q.get("q", "")))
        exports = {"/api/export.csv": (app.store.export_csv, "text/csv"),
                   "/api/export.json": (app.store.export_json, "application/json"),
                   "/api/export.md": (app.store.export_md, "text/markdown")}
        if url.path in exports:
            export, kind = exports[url.path]
            name = "md_collection" + Path(url.path).suffix
            return self._send(export(app.library), f"{kind}; charset=utf-8",
                              headers=[("Content-Disposition", f'attachment; filename="{name}"')])
        if parts[0] == "pic" and len(parts) == 2:
            p = app.library.picture(int(parts[1]))
            if p:
                return self._send(p.read_bytes(), f"image/{p.suffix[1:].replace('jpg', 'jpeg')}",
                                  headers=[("Cache-Control", "max-age=86400")])
        if parts[0] in ("tile", "count") and len(parts) == 2 and app.review:
            i = int(parts[1])
            if 0 <= i < len(app.review):
                return self._png(app.review[i]["image" if parts[0] == "tile" else "count_img"])
        self._send({"error": "not found"}, code=404)

    def _post(self):
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            raise ValueError(tr("需要 JSON"))
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        app, out = self.app, {"ok": True}
        match self.path:
            case "/api/library":
                root = str(body["root"]).strip().strip('"')
                if not root:
                    raise ValueError(tr("请先选择文件夹"))
                app._idle()
                threading.Thread(target=app.load_library, args=(root,), daemon=True).start()
            case "/api/fetch":
                app.stop_fetch() if body.get("stop") is True else app.fetch_cards()
            case "/api/pick":
                out["root"] = app.pick_folder() if app.pick_folder else ""
            case "/api/start":
                app.start(auto=body.get("auto") is True, confirm=body.get("confirm") is True)
                if app.focus_game:
                    app.focus_game()
            case "/api/check":
                app.start_check(str(body["rarity"]), body.get("auto") is True, body.get("redo") is True)
                if app.focus_game:
                    app.focus_game()
            case "/api/free":
                n = body.get("free")
                app.store.set_free(int(body["card"]), str(body["rarity"]), None if n is None else int(n))
            case "/api/stop":
                out.update(app.stop())
            case "/api/edit":
                app.edit(int(body["i"]), body.get("card"), body.get("count"), body.get("finish"))
            case "/api/save":
                app.save()
            case "/api/missing":
                app.drop_missing(body.get("remove", []))
            case "/api/undo":
                app.undo()
            case "/api/discard":
                app.discard()
            case "/api/sync":
                app.auto_sync() if body.get("auto") is True else app.sync()
            case "/api/check-cards":
                app.check_cards()
            case "/api/update-all":
                app.update_all()
            case "/api/settings":
                if "auto_update" in body:
                    app.set_auto_update(body["auto_update"] is True)
                if "language" in body:
                    app.set_language(str(body["language"]))
            case "/api/lock":
                app.store.set_lock(int(body["card"]), body["locked"] is True)
            case "/api/copies":
                app.store.set_copies(int(body["card"]), str(body["rarity"]), int(body["art"]), body["counts"])
            case _:
                return self._send({"error": "not found"}, code=404)
        self._send(out)


def make_server(app, port):
    handler = type("BoundHandler", (Handler,), {"app": app})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)
