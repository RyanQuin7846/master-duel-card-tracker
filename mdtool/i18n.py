"""Interface languages. Chinese texts are the keys; i18n.json holds [Japanese, English] for each."""
import ctypes
import json
import os

from .paths import STATIC

LANGUAGES = {"zh": "zh-CN", "ja": "ja-JP", "en": "en-US"}
TABLE = json.loads((STATIC / "i18n.json").read_text("utf-8"))
_current = "zh"


def system():
    """The Windows display language, or English if we do not have it."""
    lang = os.environ.get("MDTOOL_LANG")
    if lang in LANGUAGES:
        return lang
    return {0x04: "zh", 0x11: "ja"}.get(ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF, "en")


def use(lang):
    global _current
    if lang not in LANGUAGES:
        raise ValueError("language")
    _current = lang


def current():
    return _current


def table(lang=None):
    """{Chinese: text} for the page. Empty for Chinese itself."""
    lang = lang or _current
    return {} if lang == "zh" else {k: v[lang == "en"] for k, v in TABLE.items()}


def tr(text, *args):
    text = text if _current == "zh" else TABLE[text][_current == "en"]
    return text.format(*args) if args else text
