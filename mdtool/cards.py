"""Card pictures and names, fetched by the user's own computer from YGOPro3's public release.

One archive holds everything: the pictures, alternate arts included, and the card databases.
Only those are unpacked. Requests contain nothing about the user, and nothing is redistributed.
"""
import http.client
import os
import re
import threading
import urllib.error
import urllib.request
import zipfile
from email.utils import parsedate_to_datetime
from pathlib import Path

from .i18n import tr

URL = "https://github.com/jwyxym/YGOPro3/releases/download/assets-latest/assets.zip"
WANTED = re.compile(r"pics/\d{1,10}\.(webp|jpg|png)|cdb/cards-(ja-JP|zh-CN|en-US)\.cdb")
NEEDED = ("cdb/cards-ja-JP.cdb", "cdb/cards-zh-CN.cdb", "cdb/cards-en-US.cdb")
MIN_PICTURES = 10000  # fewer means a broken archive
MAX_FILE = 100 << 20
CHUNK = 1 << 18
TRIES = 5  # broken connections in a row


class Cancelled(Exception):
    pass


def ready(root):
    return (Path(root) / "complete").exists()


def release(root):
    """(tag, date) of what is unpacked there. The date is ISO text, or empty if unknown."""
    path = Path(root) / "complete"
    lines = path.read_text("utf-8").split("\n") if path.exists() else []
    return (lines + ["", ""])[0], (lines + ["", ""])[1]


def _mark(response):
    try:
        date = parsedate_to_datetime(response.headers["Last-Modified"]).isoformat()
    except (TypeError, ValueError):
        date = ""
    return f"{response.headers.get('ETag') or ''}\n{date}"


def newer(root):
    """Asks GitHub whether there is a newer release, without downloading it."""
    try:
        with _open() as r:
            return _mark(r).split("\n")[0] != release(root)[0]
    except (OSError, http.client.HTTPException) as e:
        raise ValueError(_explain(e)) from e


def _open(offset=0, tag=""):
    headers = {"User-Agent": "mdtool"}
    if offset:
        headers |= {"Range": f"bytes={offset}-", "If-Range": tag}  # a new release starts over
    return urllib.request.urlopen(urllib.request.Request(URL, headers=headers), timeout=30)


def _explain(e):
    if isinstance(e, urllib.error.HTTPError):
        return tr("GitHub 返回错误 {0}，YGOPro3 可能正在更新资源包，请稍后再继续", e.code)
    return tr("连不上 GitHub，请检查网络后继续（{0}）", getattr(e, "reason", e) or type(e).__name__)


def _fetch(part, note, have, progress, cancel, pause):
    """Downloads to `part`, continuing where it stopped. Returns the release's mark, or None if `have` is current."""
    failed = 0
    while True:
        offset = part.stat().st_size if part.exists() and note.exists() else 0
        before = offset
        try:
            with _open(offset, note.read_text("utf-8").split("\n")[0] if offset else "") as r:
                mark = _mark(r)
                if have and mark.split("\n")[0] == have:
                    return None
                if r.status != 206:
                    offset = 0
                total = offset + int(r.headers["Content-Length"])
                with open(part, "ab" if offset else "wb") as f:
                    note.write_text(mark, "utf-8", newline="\n")
                    while chunk := r.read(CHUNK):
                        if cancel.is_set():
                            raise Cancelled
                        f.write(chunk)
                        offset += len(chunk)
                        progress("download", offset, total)
            if offset == total:
                return mark
            last = OSError(tr("连接中断"))
        except urllib.error.HTTPError as e:
            if e.code == 416:
                if (e.headers.get("Content-Range") or "").endswith(f"/{offset}"):
                    return note.read_text("utf-8")  # all there; stopped while unpacking
                part.unlink()
                last = e
            else:
                raise ValueError(_explain(e)) from e
        except (OSError, http.client.HTTPException) as e:
            last = e
        failed = 1 if offset > before else failed + 1
        if failed >= TRIES:
            raise ValueError(_explain(last))
        if cancel.wait(pause):
            raise Cancelled


def _unpack(archive, root, progress, cancel):
    with zipfile.ZipFile(archive) as z:
        files = [i for i in z.infolist() if WANTED.fullmatch(i.filename) and i.file_size < MAX_FILE]
        names = {i.filename for i in files}
        if not names.issuperset(NEEDED) or len(names) < MIN_PICTURES:
            raise ValueError(tr("YGOPro3 的资源包内容和预期不同，可能改了格式。请改用已安装的 YGOPro 文件夹"))
        for n, i in enumerate(files):
            if cancel.is_set():
                raise Cancelled
            path = root / i.filename
            if not (path.suffix != ".cdb" and path.exists() and path.stat().st_size == i.file_size):
                part = path.with_name(path.name + ".part")
                part.write_bytes(z.read(i))  # checks the CRC
                os.replace(part, path)
            if n % 50 == 0:
                progress("unpack", n, len(files))


def download(root, progress=lambda phase, done, total: None, cancel=None, pause=2.0):
    """Fetches or updates the cards. Can be stopped and continued. Returns whether anything was new."""
    root, cancel = Path(root), cancel or threading.Event()
    for d in ("pics", "cdb"):
        (root / d).mkdir(parents=True, exist_ok=True)
    part, note, done = root / "assets.zip.part", root / "assets.tag", root / "complete"
    mark = _fetch(part, note, release(root)[0], progress, cancel, pause)
    if mark is None:
        return False
    try:
        _unpack(part, root, progress, cancel)
    except (zipfile.BadZipFile, EOFError) as e:
        part.unlink()
        raise ValueError(tr("下载的资源包已损坏，请点继续重新下载")) from e
    done.write_text(mark, "utf-8", newline="\n")
    part.unlink()
    note.unlink()
    return True
