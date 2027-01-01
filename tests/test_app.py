import json
import shutil
import sqlite3
import threading
import urllib.error
import urllib.request

import pytest

from mdtool.library import Library
from mdtool.server import App, make_server


def test_classic_ygopro_folder(library, tmp_path):
    """One Chinese cards.cdb next to pics."""
    root = tmp_path / "ygopro"
    (root / "pics").mkdir(parents=True)
    ids = [14558127, 14558128, 76072561]
    db = sqlite3.connect(root / "cards.cdb")
    db.execute("create table texts (id integer, name text)")
    db.execute("create table datas (id integer, alias integer)")
    for i in ids:
        db.execute("insert into texts values (?, ?)", (i, library.cn[i]))
        db.execute("insert into datas values (?, ?)", (i, 14558127 if i == 14558128 else 0))
        shutil.copy(library.root / "pics" / f"{i}.webp", root / "pics")
    db.commit()
    db.close()
    small = Library(root, tmp_path / "index.npz")
    assert small.canon[14558128] == 14558127 and small.names(76072561)["cn"] == library.cn[76072561]


def test_wrong_folder_is_explained(tmp_path):
    with pytest.raises(ValueError, match="卡片数据库"):
        Library(tmp_path, tmp_path / "index.npz")


def test_first_start_and_folder_picker(tmp_path):
    app = App(tmp_path)
    app.pick_folder = lambda: "D:\\somewhere"
    server = make_server(app, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        state = json.load(urllib.request.urlopen(base + "/api/state"))
        assert state["library"] is None and state["can_pick"] and state["version"]
        post = lambda **h: urllib.request.urlopen(urllib.request.Request(
            base + "/api/pick", b"{}", {"Content-Type": "application/json", **h}))
        assert json.load(post())["root"] == "D:\\somewhere"
        with pytest.raises(urllib.error.HTTPError, match="403"):
            post(Origin="http://evil.example")
        assert "准备卡片数据" in urllib.request.urlopen(base + "/").read().decode()
    finally:
        server.shutdown()
