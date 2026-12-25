"""Windows build inputs made from one place each: the icon (icon.png) and exe details (core/version.py)."""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from core.version import APP_NAME, SOURCE_URL, __version__  # noqa: E402

ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
VERSION_FILE = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Papyrus contributors'),
      StringStruct('FileDescription', '{name}'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', '{name}'),
      StringStruct('LegalCopyright', 'AGPL-3.0. Source: {url}'),
      StringStruct('OriginalFilename', '{name}.exe'),
      StringStruct('ProductName', '{name}'),
      StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def make(folder: str) -> tuple:
    """(icon path, version file path)"""
    from PIL import Image
    os.makedirs(folder, exist_ok=True)
    icon, details = os.path.join(folder, "papyrus.ico"), os.path.join(folder, "version_info.txt")
    picture = Image.open(os.path.join(ROOT, "icon.png")).convert("RGBA")
    side = max(picture.size)
    square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    square.paste(picture, ((side - picture.width) // 2, (side - picture.height) // 2))
    square.save(icon, sizes=[(size, size) for size in ICON_SIZES])
    numbers = tuple(([int(part) for part in __version__.split(".")] + [0, 0, 0, 0])[:4])
    with open(details, "w", encoding="utf-8") as handle:
        handle.write(VERSION_FILE.format(numbers=numbers, name=APP_NAME, version=__version__, url=SOURCE_URL))
    return icon, details


if __name__ == "__main__":
    print(*make(os.path.join(ROOT, "build", "windows")))
