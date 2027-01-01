"""Where bundled files and the user's own data live."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODELS = HERE / "models"
STATIC = HERE / "static"


def _writable(folder):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".write-test"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def data_dir():
    """Next to the program, so the folder can be moved; the user profile if that is read-only."""
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) else HERE.parent
    if _writable(base / "data"):
        return base / "data"
    fallback = Path(os.environ["LOCALAPPDATA"]) / "MDCardTracker"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def find_ygopro():
    """Common install places, for the first start."""
    roots = [f"{d}:\\" for d in "CDEFG" if os.path.exists(f"{d}:\\")]
    for root in roots:
        for parent in ("", "Program Files", "Program Files (x86)", "Games"):
            for name in ("ygopro3", "ygopro", "MyCardLibrary\\ygopro"):
                p = Path(root, parent, name)
                if (p / "pics").is_dir() and ((p / "cdb").is_dir() or (p / "cards.cdb").exists()):
                    return str(p)
    return ""
