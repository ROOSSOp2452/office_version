"""Rasterize the code-native application mark for Windows packaging."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PIL import Image

root = Path(__file__).resolve().parents[1]
image = QImage(256, 256, QImage.Format.Format_ARGB32)
image.fill(Qt.GlobalColor.transparent)
painter = QPainter(image)
QSvgRenderer(str(root / 'desktop/docver.svg')).render(painter)
painter.end()
image.save(str(root / 'build_work/docver.png'))
Image.open(root / 'build_work/docver.png').save(root / 'desktop/docver.ico', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])
