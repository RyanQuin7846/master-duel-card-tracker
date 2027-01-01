import io
import sqlite3
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np
import pytest

from mdtool import cards
from mdtool.library import describe
from mdtool.server import ONLINE, App

IDS = (100, 101, 200)


def picture(seed):
    img = np.random.default_rng(seed).integers(0, 255, (12, 8, 3), np.uint8)
    return cv2.imencode(".webp", cv2.resize(img, (268, 391)))[1].tobytes()


def archive(folder, extra=(), ids=IDS, leave_out=()):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for lang in ("ja-JP", "zh-CN", "en-US"):
            made = folder / "made.cdb"
            made.unlink(missing_ok=True)
            db = sqlite3.connect(made)
            db.execute("create table texts (id integer, name text)")
            db.execute("create table datas (id integer, alias integer)")
            for i in ids:
                alias = 100 if i == 101 else 0
                db.execute("insert into texts values (?, ?)", (i, f"{lang}{alias or i}"))
                db.execute("insert into datas values (?, ?)", (i, alias))
            db.commit()
            db.close()
            if lang not in leave_out:
                z.writestr(f"cdb/cards-{lang}.cdb", made.read_bytes())
        for i in ids:
            z.writestr(f"pics/{i}.webp", picture(i))
        for name in ("script/c100.lua", "../evil.webp", "pics/../../evil.webp", "pics/back.webp", *extra):
            z.writestr(name, b"x" * 1000)
    return out.getvalue()


class Site:
    """A download server with ranges. cut: bytes after which a connection is dropped, one per request."""

    def __init__(self):
        self.body, self.tag, self.status, self.cut, self.ranges, self.gate = b"", '"v1"', 200, [], [], None
        site = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                want, start = self.headers.get("Range"), 0
                site.ranges.append(want)
                if site.status != 200:
                    return self.send_error(site.status)
                if want and self.headers.get("If-Range") == site.tag:
                    start = int(want[6:-1])
                if start >= len(site.body):
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(site.body)}")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                self.send_response(206 if start else 200)
                self.send_header("ETag", site.tag)
                self.send_header("Last-Modified", "Thu, 31 Dec 2026 10:25:01 GMT")
                self.send_header("Content-Length", str(len(site.body) - start))
                self.end_headers()
                end = start + site.cut.pop(0) if site.cut else len(site.body)
                try:
                    self.wfile.write(site.body[start:end if not site.gate else start + 2000])
                    if site.gate:
                        site.gate.wait(5)
                        self.wfile.write(site.body[start + 2000:end])
                except OSError:
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def site(monkeypatch, tmp_path):
    s = Site()
    s.body = archive(tmp_path)
    monkeypatch.setattr(cards, "URL", f"http://127.0.0.1:{s.server.server_address[1]}/assets.zip")
    monkeypatch.setattr(cards, "MIN_PICTURES", 3)
    monkeypatch.setattr(cards, "CHUNK", 1000)
    yield s
    s.server.shutdown()


def fetch(root):
    return cards.download(root, pause=0)


def test_download_then_library(site, tmp_path):
    from mdtool.library import Library
    root = tmp_path / "a" / "cards"
    assert fetch(root) is True and cards.ready(root)
    files = {p.relative_to(tmp_path / "a").as_posix() for p in (tmp_path / "a").rglob("*") if p.is_file()}
    assert files == {"cards/complete", *(f"cards/pics/{i}.webp" for i in IDS),
                     *(f"cards/cdb/cards-{x}.cdb" for x in ("ja-JP", "zh-CN", "en-US"))}  # nothing else, nothing outside
    lib = Library(root, tmp_path / "index.npz")
    assert lib.names(101) == {"ja": "ja-JP100", "cn": "zh-CN100", "en": "en-US100"}
    art = cv2.imread(str(root / "pics" / "101.webp"))
    card, score, _, which = lib.match(np.array([[describe(art)]], np.float32))[0]
    assert (card, which) == (100, 101) and score > 0.99


def test_dropped_connections_continue_where_they_stopped(site, tmp_path):
    site.cut = [5000, 7000]
    assert fetch(tmp_path / "c")
    assert site.ranges[0] is None and int(site.ranges[1][6:-1]) <= 5000 and len(site.ranges) == 3


def test_gives_up_when_nothing_arrives(site, tmp_path):
    site.cut = [0] * 20
    with pytest.raises(ValueError, match="连不上"):
        fetch(tmp_path / "c")
    assert len(site.ranges) == cards.TRIES and not cards.ready(tmp_path / "c")


def test_new_release_while_half_done_starts_over(site, tmp_path, monkeypatch):
    site.cut = [5000] + [0] * 9
    with pytest.raises(ValueError):
        fetch(tmp_path / "c")
    site.cut, site.tag, site.body = [], '"v2"', archive(tmp_path, ids=(*IDS, 300))
    assert fetch(tmp_path / "c") and (tmp_path / "c" / "pics" / "300.webp").exists()


def test_update_only_when_there_is_something_new(site, tmp_path):
    root = tmp_path / "c"
    fetch(root)
    assert fetch(root) is False
    site.tag, site.body = '"v2"', archive(tmp_path, ids=(*IDS, 300))
    assert fetch(root) is True and (root / "pics" / "300.webp").exists()


def test_errors_are_explained(site, tmp_path):
    site.status = 404
    with pytest.raises(ValueError, match="404"):
        fetch(tmp_path / "c")
    site.status, good = 200, site.body
    site.body = good[:-4000] + b"\0" * 4000
    with pytest.raises(ValueError, match="损坏"):
        fetch(tmp_path / "c")
    site.body = archive(tmp_path, leave_out=("zh-CN",))
    with pytest.raises(ValueError, match="格式"):
        fetch(tmp_path / "d")
    site.body = good
    assert fetch(tmp_path / "c")


def test_stopped_while_unpacking_does_not_download_again(site, tmp_path):
    stop = threading.Event()
    with pytest.raises(cards.Cancelled):
        cards.download(tmp_path / "c", lambda phase, *n: phase == "unpack" and stop.set(), stop, 0)
    assert not cards.ready(tmp_path / "c")
    site.body, whole = b"?" * len(site.body), site.body  # a second download would be noticed
    assert fetch(tmp_path / "c") and site.ranges[-1] == f"bytes={len(whole)}-"


def wait(app):
    for _ in range(300):
        if not app.fetching:
            return
        time.sleep(0.02)
    raise AssertionError("still fetching")


def test_first_start_downloads_and_next_start_does_not(site, tmp_path):
    app = App(tmp_path / "data")
    app.open_cards(search=lambda: "")
    wait(app)
    assert not app.fetch_error and app.state()["library"]["online"] and app.config["ygopro3"] == ONLINE
    (tmp_path / "data").rename(tmp_path / "moved")
    again = App(tmp_path / "moved")
    again.open_cards(search=lambda: "D:\\other")
    assert again.library.root == tmp_path / "moved" / "cards" and not again.fetching


def until(what):
    for _ in range(300):
        if what():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


@pytest.fixture
def started(site, tmp_path):
    app = App(tmp_path / "data")
    app.open_cards(search=lambda: "")
    wait(app)
    return app


def test_check_only_reports(site, started):
    assert started.state()["library"]["date"].startswith("2026-12-31")
    started.check_cards()
    until(lambda: started.card_check == "current")
    site.tag = '"v2"'
    started.check_cards()
    until(lambda: started.card_check == "new")
    assert cards.release(started.cards_dir)[0] == '"v1"' and not started.fetching
    site.status = 503
    started.check_cards()
    until(lambda: started.card_check == "error")
    assert "503" in started.state()["card_error"] and started.library


def test_check_at_start_can_be_turned_off(site, started, tmp_path):
    started.set_auto_update(False)
    asked = len(site.ranges)
    again = App(tmp_path / "data")
    again.open_cards()
    assert again.state()["auto_update"] is False and again.card_check == "" and len(site.ranges) == asked
    again.set_auto_update(True)
    third = App(tmp_path / "data")
    third.open_cards()
    until(lambda: third.card_check == "current")


def test_update_all_does_cards_before_usage(site, started, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(App, "_sync", lambda self: (seen.append(300 in self.library.ja), setattr(self, "syncing", False)))
    site.tag, site.body = '"v2"', archive(tmp_path, ids=(*IDS, 300))
    started.update_all()
    until(lambda: seen)
    assert seen == [True] and started.card_check == "current"
    site.status = 503  # cards fail: usage is still updated
    started.update_all()
    until(lambda: len(seen) == 2)
    assert "503" in started.fetch_error


def test_release_fetched_during_a_recording_is_loaded_later(site, started, tmp_path):
    site.tag, site.body = '"v2"', archive(tmp_path, ids=(*IDS, 300))
    cards.download(started.cards_dir, pause=0)  # unpacked, but the library is still the old one
    assert 300 not in started.library.ja
    started.fetch_cards()
    wait(started)
    assert 300 in started.library.ja


def test_usage_is_refreshed_once_when_old(started, monkeypatch):
    from datetime import datetime, timedelta, timezone
    calls = []
    monkeypatch.setattr(App, "sync", lambda self: calls.append(1))
    ago = lambda d: {"synced": (datetime.now(timezone.utc) - timedelta(days=d)).isoformat(), "cards": {}}
    started.meta = ago(3)
    started.auto_sync()
    assert not calls and not started.state()["usage"]["old"]
    started.meta = ago(8)
    started.set_auto_update(False)
    started.auto_sync()
    assert not calls and started.state()["usage"]["old"]
    started.set_auto_update(True)
    started.auto_sync()
    started.auto_sync()
    assert calls == [1]


def test_failed_sync_keeps_old_usage(started, monkeypatch):
    from mdtool import meta
    old = {"synced": "2026-01-01T00:00:00+00:00", "cards": {}}
    started.meta = old

    def fail(progress):
        raise ValueError("连不上 MDM")
    monkeypatch.setattr(meta, "fetch", fail)
    started.sync()
    until(lambda: not started.syncing)
    assert started.meta is old and "连不上" in started.state()["usage"]["text"]


def test_pause_then_continue(site, tmp_path):
    site.gate = threading.Event()
    app = App(tmp_path / "data")
    app.open_cards(search=lambda: "")
    for _ in range(200):
        if app.fetching["done"]:
            break
        time.sleep(0.02)
    app.stop_fetch()
    site.gate.set()
    wait(app)
    assert app.library is None and "暂停" in app.state()["fetch_error"]
    site.gate = None
    app.fetch_cards()
    wait(app)
    assert app.library and site.ranges[-1]
