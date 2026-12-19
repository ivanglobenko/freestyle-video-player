"""Rebuild packaging/icons/freestyle-icon.icns from the application SVG.

The .ico for Windows comes with the design (docs/design/ui-redesign/icon);
macOS needs .icns, which Pillow writes from a 1024 px rendering.
Run: QT_QPA_PLATFORM=offscreen python tools/make_icons.py
"""
from io import BytesIO
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]


def main():
    app = QGuiApplication([])  # noqa: F841  (QPainter needs it)
    renderer = QSvgRenderer(str(ROOT / "src/freestyle_video_player/data/icon.svg"))
    image = QImage(1024, 1024, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    picture = Image.open(BytesIO(bytes(data))).convert("RGBA")
    picture.save(ROOT / "packaging/icons/freestyle-icon.icns",
                 sizes=[(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512), (1024, 1024)])


if __name__ == "__main__":
    main()
