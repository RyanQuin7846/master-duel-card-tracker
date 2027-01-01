"""Collects every text that has to be translated, and every Chinese text that escapes translation."""
import ast
import re
from html.parser import HTMLParser
from pathlib import Path

CODE = Path(__file__).parent.parent / "mdtool"
CHINESE = re.compile("[\u4e00-\u9fff]")
OWN_NAMES = {"中文", "日本語", "English"}  # the language menu


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.texts, self.inside = [], ""

    def handle_starttag(self, tag, attrs):
        self.inside = tag
        self.texts += [v for k, v in attrs if v and CHINESE.search(v)]

    def handle_data(self, data):
        if self.inside not in ("script", "style") and CHINESE.search(data) and data.strip() not in OWN_NAMES:
            self.texts.append(data.strip())


def page_texts():
    source = (CODE / "static" / "index.html").read_text("utf-8")
    page = Page()
    page.feed(source)
    call = r"\bT\('([^']*)'"
    script = source.split("<script>", 1)[1]
    return page.texts + re.findall(call, script), CHINESE.findall(re.sub(call, "", script))


def code_texts():
    used, escaped = [], []
    for path in sorted(CODE.glob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        fine = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}  # docstrings
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "tr" and isinstance(n.args[0], ast.Constant):
                used.append(n.args[0].value)
                fine.add(id(n.args[0]))
            if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in ("HEADER", "NAME"):  # translated when used
                for c in ast.walk(n.value):
                    if isinstance(c, ast.Constant) and CHINESE.search(str(c.value)):
                        used.append(c.value)
                        fine.add(id(c))
        escaped += [f"{path.name}:{n.lineno} {n.value}" for n in ast.walk(tree)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str) and CHINESE.search(n.value)
                    and id(n) not in fine]
    return used, escaped
