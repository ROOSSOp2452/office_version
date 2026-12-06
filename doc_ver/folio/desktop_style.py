"""Light Windows appearance for the Doc-Ver desktop workspace."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout


class ToolbarButton(QPushButton):
    def __init__(self, symbol, caption, value, dropdown=False):
        super().__init__()
        self.setObjectName("tool")
        self.setFixedHeight(50)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 3, 12, 3)
        icon = QLabel()
        pixmap = QPixmap(36, 36)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("white"), 1.4))
        if symbol == "repository":
            painter.drawRoundedRect(3, 2, 12, 14, 1, 1)
            painter.drawLine(3, 12, 15, 12)
            painter.drawLine(6, 3, 6, 11)
        elif symbol == "branch":
            for x, y in ((3, 1), (3, 12), (11, 4)):
                painter.drawEllipse(x, y, 4, 4)
            painter.drawLine(5, 5, 5, 12)
            painter.drawLine(6, 12, 12, 8)
        elif symbol == "account":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#e3eaf1"))
            painter.drawEllipse(0, 0, 18, 18)
            painter.setBrush(QColor("#50667a"))
            painter.drawEllipse(6, 3, 6, 6)
            painter.drawRoundedRect(3, 10, 12, 5, 3, 3)
        else:
            painter.drawLine(9, 13, 9, 2)
            painter.drawLine(9, 2, 5, 6)
            painter.drawLine(9, 2, 13, 6)
            painter.drawLine(3, 15, 15, 15)
        painter.end()
        icon.setPixmap(pixmap)
        layout.addWidget(icon)
        labels = QVBoxLayout()
        labels.setSpacing(0)
        self.caption = QLabel(caption)
        self.caption.setObjectName("caption")
        labels.addWidget(self.caption)
        self.value = QLabel()
        self.value.setTextFormat(Qt.TextFormat.PlainText)
        self.value.setObjectName("toolValue")
        labels.addWidget(self.value)
        layout.addLayout(labels, 1)
        if dropdown:
            layout.addWidget(QLabel("▾"))
        for label in self.findChildren(QLabel):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.set_value(value)

    def set_value(self, value):
        self.value.setText(value)
        self.setAccessibleName(self.caption.text() + " " + value)
        self.setToolTip(value)


STYLE = """
QWidget { font: 9pt 'Segoe UI'; color: #24292f; background: #ffffff; }
QMenuBar, QWidget#toolbar, QPushButton#tool { background: #24292e; color: white; }
QMenuBar::item { padding: 4px 9px; background: transparent; }
QMenuBar::item:selected, QPushButton#tool:hover, QPushButton#tool:focus { background: #343a40; }
QPushButton#tool { border: 0; border-right: 1px solid #444b52; border-radius: 0; padding: 0; }
QPushButton#tool QLabel { background: transparent; color: white; }
QLabel#toolValue { font-weight: 600; }
QLabel#toolIcon { font-size: 16pt; }
QLabel#caption { font-size: 8pt; color: #c9d1d9; }
QWidget#sidebar, QWidget#composer { background: #f6f8fa; }
QTabWidget::pane { border: 0; border-top: 1px solid #d1d5da; }
QTabBar::tab { background: #f6f8fa; padding: 8px; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #24292f; border-bottom: 2px solid #0969da; font-weight: 600; }
QListWidget, QTableView { border: 0; outline: 0; gridline-color: #d8dee4; }
QListWidget::item { padding: 6px; }
QListWidget::item:selected { background: #dbeafe; color: #24292f; }
QPushButton, QComboBox { border: 1px solid #c8cdd2; background: #f6f8fa; border-radius: 4px; padding: 4px 9px; }
QPushButton:hover { background: #eaeef2; }
QLineEdit, QPlainTextEdit { border: 1px solid #c8cdd2; border-radius: 4px; padding: 4px; }
QLineEdit:focus, QPlainTextEdit:focus, QPushButton:focus { border: 1px solid #0969da; }
QPushButton#primary { background: #0969da; color: white; border-color: #0860ca; font-weight: 600; }
QPushButton#primary:hover { background: #075bbf; }
QPushButton#primary:disabled { background: #94bcec; border-color: #94bcec; }
QLabel#heading { font-size: 17pt; font-weight: 600; }
QLabel#strip, QCheckBox#strip, QHeaderView::section { background: #f6f8fa; padding: 6px 10px; border: 0; border-bottom: 1px solid #d1d5da; }
QSplitter::handle { background: #d1d5da; }
QMenu { border: 1px solid #d1d5da; padding: 4px; }
QMenu::item { padding: 5px 20px; }
QMenu::item:selected { color: white; background: #0969da; }
"""

DARK_STYLE = STYLE
for light, dark in (("#ffffff", "#0d1117"), ("#24292f", "#e6edf3"),
                    ("#f6f8fa", "#161b22"), ("#d1d5da", "#30363d"),
                    ("#c8cdd2", "#484f58"), ("#eaeef2", "#30363d"),
                    ("#dbeafe", "#26456b")):
    DARK_STYLE = DARK_STYLE.replace(light, dark)
