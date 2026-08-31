"""Generate assets/app.ico from the app's own icon artwork.

Renders the same rounded tile + dot that the tray and window icon use, at
several sizes with Qt, then packs them into one multi-resolution .ico with
Pillow. Reusing ``make_icon()`` rather than drawing something new here means the
installed shortcut, the taskbar button and the tray icon can never disagree.

Run from the project root:
    python packaging/make_icon.py
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image                                        # noqa: E402
from PySide6.QtWidgets import QApplication                   # noqa: E402

from observer.ui.main_window import make_icon                # noqa: E402
from observer.ui import theme                                # noqa: E402

# Windows picks from these: 16 for the tray, 32 for the taskbar, 256 for the
# large icon view in Explorer.
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "app.ico")


def render(size: int, tmpdir: str) -> Image.Image:
    # Draw at the target size rather than scaling a 32px original.
    pixmap = make_icon(theme.SERIES[0], size=size).pixmap(size, size)
    path = os.path.join(tmpdir, f"icon_{size}.png")
    if not pixmap.save(path, "PNG"):
        raise RuntimeError(f"Qt failed to write {path}")
    with Image.open(path) as img:
        return img.convert("RGBA")


def main() -> int:
    app = QApplication(sys.argv)                             # noqa: F841
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        images = [render(s, tmp) for s in SIZES]
        # Pillow writes a proper multi-size ICO from the largest image plus the
        # rest as appended frames.
        images[-1].save(OUT, format="ICO",
                        sizes=[(s, s) for s in SIZES],
                        append_images=images[:-1])
    print(f"wrote {OUT} ({os.path.getsize(OUT):,} bytes, sizes {SIZES})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
