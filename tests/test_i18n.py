import csv
import io
import json
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request

import pytest
from texts import code_texts, page_texts

from mdtool import i18n
from mdtool.server import App, make_server, page


def needed():
    return set(page_texts()[0]) | set(code_texts()[0])


@pytest.fixture(autouse=True)
def back_to_chinese():
    yield
    i18n.use("zh")


def test_nothing_is_left_untranslated():
    assert page_texts()[1] == [] and code_texts()[1] == []
    assert needed() - set(i18n.TABLE) == set()


def test_no_leftovers_in_the_table():
    assert set(i18n.TABLE) - needed() == set()


def test_translations_fit_their_source():
    for source, both in i18n.TABLE.items():
        assert len(both) == 2
        for text in both:
            assert text.strip(), source
            assert sorted(re.findall(r"\{\d\}", text)) == sorted(re.findall(r"\{\d\}", source)), source
            assert not set(text) & set('<>"`'), source  # they are put into html
        assert not re.search("[\u3040-\u30ff\u4e00-\u9fff，。：（）]", both[1]), source


def test_default_language_follows_windows(monkeypatch):
    class Windows:
        class windll:
            class kernel32:
                GetUserDefaultUILanguage = None
    monkeypatch.delenv("MDTOOL_LANG", raising=False)
    monkeypatch.setattr(i18n, "ctypes", Windows)
    for code, lang in ((0x804, "zh"), (0x404, "zh"), (0x411, "ja"), (0x409, "en"), (0x407, "en")):
        Windows.windll.kernel32.GetUserDefaultUILanguage = staticmethod(lambda c=code: c)
        assert i18n.system() == lang


def test_switching(tmp_path, library):
    app, renamed = App(tmp_path), []
    app.language_changed = lambda: renamed.append(i18n.current())
    server = make_server(app, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def choose(lang):
        urllib.request.urlopen(urllib.request.Request(base + "/api/settings", json.dumps({"language": lang}).encode(),
                                                      {"Content-Type": "application/json"}))
        return urllib.request.urlopen(base + "/").read().decode()
    try:
        html = choose("ja")
        assert '<html lang="ja-JP">' in html and "記録を開始" in html
        with pytest.raises(ValueError, match="先にカードデータ"):
            app.start()
        html = choose("en")
        assert '<html lang="en-US">' in html and "Start recording" in html and renamed == ["ja", "en"]
        assert App(tmp_path).config["language"] == "en" and i18n.current() == "en"
        app.store.all = lambda: [{"card": 14558127, "rarity": "UR", "count": 2, "updated": "",
                                  "arts": [{"art": 14558128, "counts": [1, 1, 0]}]}]
        app.library = library
        get = lambda kind: urllib.request.urlopen(f"{base}/api/export.{kind}").read().decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(get("csv"))))
        assert rows[0][4:9] == ["Art", "Basic", "Glossy", "Royal", "Total"] and rows[1][4:9] == ["Alt art", "1", "1", "0", "2"]
        lines = [[c.strip() for c in l.strip("|").split("|")] for l in get("md").splitlines()]
        assert lines[0] == rows[0] and set(lines[1]) == {"---"} and lines[2] == rows[1]
        card, = json.loads(get("json"))["cards"]
        assert card["arts"] == [{"art": 14558128, "kind": "alt", "basic": 1, "shiny": 1, "royal": 0}] and card["count"] == 2
        assert '<html lang="zh-CN">' in choose("zh")
        with pytest.raises(urllib.error.HTTPError, match="400"):
            choose("xx")
    finally:
        server.shutdown()


def test_page_script_is_valid(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("needs Node.js")
    for lang in i18n.LANGUAGES:
        i18n.use(lang)
        script = tmp_path / "page.js"
        script.write_text(page().decode().split("<script>", 1)[1].split("</script>")[0], "utf-8")
        done = subprocess.run([node, "--check", str(script)], capture_output=True, text=True, encoding="utf-8")
        assert done.returncode == 0, done.stderr[:500]
