"""Builds dist/MDCardTracker and a clean zip.  uv run python packaging/build.py"""
import importlib.metadata as md
import re
import shutil
import sys
import zipfile
from pathlib import Path

import PyInstaller.__main__
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from mdtool import NAME, __version__  # noqa: E402

EXE = "MDCardTracker"
WORK, DIST = ROOT / "build", ROOT / "dist"
OUT = DIST / EXE
ALLOWED_MODELS = {"digits.npz", "panel_digits.npz", "finish.npz"}
SHIPPED = ["numpy", "opencv-python-headless", "pillow", "pywebview", "pythonnet",
           "clr-loader", "cffi", "pycparser", "proxy-tools", "bottle", "typing-extensions", "pyinstaller"]


def icon(path):
    big = Image.new("RGBA", (1024, 1024))
    d = ImageDraw.Draw(big)
    d.rounded_rectangle((32, 32, 992, 992), 190, fill="#16304a")
    d.rounded_rectangle((210, 190, 620, 770), 44, fill="#3b6a91")
    d.rounded_rectangle((380, 260, 810, 860), 44, fill="#e6eef5", outline="#16304a", width=28)
    d.line([(478, 570), (575, 668), (725, 462)], fill="#7f9a12", width=74, joint="curve")
    big.save(path, sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])


def version_file(path):
    n = tuple(map(int, __version__.split("."))) + (0,)
    fields = {"FileDescription": NAME, "ProductName": NAME, "FileVersion": __version__,
              "ProductVersion": __version__, "OriginalFilename": EXE + ".exe"}
    items = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in fields.items())
    path.write_text(f"VSVersionInfo(ffi=FixedFileInfo(filevers={n}, prodvers={n}), kids=["
                    f"StringFileInfo([StringTable('080404b0', [{items}])]),"
                    f"VarFileInfo([VarStruct('Translation', [2052, 1200])])])", "utf-8")


def licenses(path):
    parts = []
    for name in SHIPPED:
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            continue
        m = dist.metadata
        parts.append(f"{'=' * 78}\n{m['Name']} {dist.version}  {m.get('License-Expression') or ''}\n{'=' * 78}")
        for f in dist.files or []:
            if re.search(r"(licen[cs]e|copying|notice)", f.name, re.I) and f.suffix.lower() in ("", ".txt", ".md", ".rst"):
                parts.append(Path(f.locate()).read_text("utf-8", "replace"))
    python = Path(sys.base_prefix) / "LICENSE.txt"
    if python.exists():
        parts.append(f"{'=' * 78}\nPython\n{'=' * 78}\n" + python.read_text("utf-8", "replace"))
    path.write_text("\n\n".join(parts), "utf-8")


def main():
    WORK.mkdir(exist_ok=True)
    kept = None
    if (OUT / "data").exists():  # a build that was used locally: keep its data
        kept = WORK / "kept-data"
        if kept.exists():
            raise SystemExit(f"{kept} 已存在，请先处理上次保留的数据")
        shutil.move(OUT / "data", kept)
    icon(WORK / "app.ico")
    version_file(WORK / "version.txt")
    sep = ";"
    PyInstaller.__main__.run([
        str(ROOT / "packaging" / "run.py"), "--name", EXE, "--noconfirm", "--windowed", "--onedir", "--noupx",
        "--distpath", str(DIST), "--workpath", str(WORK), "--specpath", str(WORK), "--paths", str(ROOT),
        "--icon", str(WORK / "app.ico"), "--version-file", str(WORK / "version.txt"), "--log-level", "WARN",
        "--add-data", f"{ROOT / 'mdtool' / 'static'}{sep}mdtool/static",
        "--add-data", f"{ROOT / 'mdtool' / 'models'}{sep}mdtool/models",
        "--exclude-module", "tkinter", "--exclude-module", "pytest", "--exclude-module", "lxml"])
    for f in OUT.rglob("opencv_videoio_ffmpeg*.dll"):  # video support, unused
        f.unlink()
    for guide in ("使用说明.txt", "使い方.txt", "README.txt"):
        shutil.copy(ROOT / "packaging" / guide, OUT)
    shutil.copy(ROOT / "LICENSE", OUT / "LICENSE.txt")
    licenses(OUT / "THIRD-PARTY-LICENSES.txt")

    models = {f.name for f in (OUT / "_internal" / "mdtool" / "models").iterdir()}
    personal = [f for f in OUT.rglob("*") if f.suffix in (".db", ".xlsx", ".bak", ".log")
                or f.name in ("config.json", "digits_user.npz", "digits_learned.npz", "index.npz", "meta.json")]
    if models != ALLOWED_MODELS or personal:
        raise SystemExit(f"打包内容不对：{models} {personal}")
    target = DIST / f"{EXE}-{__version__}-win64.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(OUT.rglob("*")):
            if f.is_file():
                z.write(f, Path(EXE) / f.relative_to(OUT))
    if kept:
        shutil.move(kept, OUT / "data")
    print(f"{target}  {target.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
