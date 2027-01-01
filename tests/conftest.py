import os

os.environ["MDTOOL_LANG"] = "zh"  # tests compare the Chinese texts

from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def library():
    root = Path(os.environ.get("YGOPRO3", r"D:\Program Files\ygopro3"))
    if not root.is_dir():
        pytest.skip("YGOPro3 not installed")
    from mdtool.library import Library
    return Library(root, Path(__file__).parent.parent / "data" / "index.npz")
