"""Shared charcoal and teal appearance for the native desktop workspace."""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QDialog, QInputDialog, QMessageBox, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout)


UI_LABELS = {
    "commit": "Save Version", "commit message": "Change Summary",
    "commit description": "Additional Notes", "commit history": "Version History",
    "push": "Upload Changes", "pull": "Download Updates",
    "fetch origin": "Check for Updates", "fetch": "Check for Updates",
    "revert commit": "Undo Version", "clone repository": "Download Project",
    "create repository": "Create Project", "repository": "Project",
    "current repository": "Current Project", "branch": "Working Copy",
    "create branch": "Create Working Copy", "merge conflict": "Conflicting Changes",
    "merge": "Combine Changes", "remote": "Cloud", "local": "This Computer",
    "stash": "Set Changes Aside", "uncommitted changes": "Unsaved Changes",
    "untracked files": "New Files", "working directory": "Project Folder",
    "head": "Current Version", "origin": "Cloud Project", "diff": "Document Changes",
    "checkout": "Switch Working Copy",
}


def ui_label(key):
    return UI_LABELS.get(key.casefold(), key)


def error_message(error):
    """Use office wording and retain the underlying reason for troubleshooting."""
    from urllib.error import HTTPError

    detail = str(error)
    if isinstance(error, HTTPError) and error.code == 401:
        friendly = "Please sign in again."
    elif "remote branch has changes" in detail.casefold() or "rejected" in detail.casefold():
        friendly = "New updates are available. Synchronize your project before uploading."
    elif "conflict" in detail.casefold():
        friendly = "Someone else changed the same document. Review both versions before continuing."
    elif isinstance(error, (OSError, TimeoutError, ConnectionError)):
        friendly = "Unable to connect to the cloud."
    else:
        friendly = "The operation could not be completed."
    return f"{friendly}\n\nTroubleshooting details: {detail}"


class ToolbarButton(QPushButton):
    def __init__(self, symbol, caption, value, dropdown=False):
        super().__init__()
        self.setObjectName("tool")
        self.setFixedHeight(48)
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
        self.icon = icon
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

    def set_symbol(self, symbol):
        pixmap = QPixmap(36, 36)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("white"), 1.4))
        if symbol == "download":
            painter.drawLine(9, 2, 9, 13)
            painter.drawLine(9, 13, 5, 9)
            painter.drawLine(9, 13, 13, 9)
            painter.drawLine(3, 15, 15, 15)
        elif symbol == "refresh":
            painter.drawArc(3, 3, 12, 12, 35 * 16, 285 * 16)
            painter.drawLine(12, 2, 15, 5)
            painter.drawLine(15, 5, 11, 6)
        elif symbol == "sync":
            painter.drawLine(3, 6, 13, 6)
            painter.drawLine(13, 6, 10, 3)
            painter.drawLine(13, 6, 10, 9)
            painter.drawLine(15, 12, 5, 12)
            painter.drawLine(5, 12, 8, 9)
            painter.drawLine(5, 12, 8, 15)
        else:
            painter.drawLine(9, 13, 9, 2)
            painter.drawLine(9, 2, 5, 6)
            painter.drawLine(9, 2, 13, 6)
            painter.drawLine(3, 15, 15, 15)
        painter.end()
        self.icon.setPixmap(pixmap)


STYLE = """
QWidget { font: 9pt 'Segoe UI'; color: #e4e9ee; background: #20252b; }
QWidget#toolbar, QWidget#composer, QMenuBar { background: #181d22; }
QLabel { background: transparent; }
QLabel#heading { font-size: 18pt; font-weight: 600; color: #61d6c3; }
QLabel#brand { font-size: 11pt; font-weight: 700; color: #61d6c3; }
QLabel#caption { color: #aab7c4; font-size: 8pt; }
QLabel#toolValue { font-weight: 600; }
QPushButton#tool { background: #181d22; border: 0; border-radius: 0; padding: 0; }
QPushButton#tool:hover { background: #303a43; }
QPushButton#tool QLabel { background: transparent; }
QPushButton, QComboBox, QToolButton { background: #2b333c; border: 1px solid #4b5865; border-radius: 4px; padding: 4px 8px; }
QPushButton:hover, QToolButton:hover { background: #35434e; }
QPushButton:checked { background: #21564f; border-color: #61d6c3; }
QPushButton:disabled, QComboBox:disabled { color: #87939e; border-color: #39434d; }
QPushButton#primary { background: #217568; color: #ffffff; font-weight: 600; }
QPushButton#syncPrimary { background: #125e55; border: 1px solid #61d6c3; font-weight: 700; padding: 3px 10px; }
QPushButton#syncPrimary[attention="true"] { background: #217568; border: 2px solid #8ce8d9; color: #ffffff; }
QPushButton#syncPrimary:hover { background: #2b8174; }
QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QAbstractSpinBox { background: #181d22; border: 1px solid #4b5865; border-radius: 3px; padding: 4px; selection-background-color: #28665d; }
QLineEdit:focus, QPlainTextEdit:focus, QPushButton:focus, QComboBox:focus { border: 1px solid #61d6c3; }
QListWidget, QTableView, QTreeView { background: #20252b; alternate-background-color: #262e36; border: 0; gridline-color: #46515c; selection-background-color: #315e68; selection-color: #ffffff; }
QListWidget::item { padding: 5px; }
QListWidget::item:selected { background: #315e68; }
QHeaderView::section, QLabel#strip, QCheckBox#strip { background: #29323b; border: 0; border-bottom: 1px solid #46515c; padding: 4px 6px; }
QTabWidget::pane { border: 0; }
QTabBar::tab { background: #181d22; padding: 6px 10px; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { border-bottom: 2px solid #61d6c3; color: #61d6c3; }
QSplitter::handle { background: #46515c; }
QSplitter::handle:hover { background: #61d6c3; }
QMenu, QComboBox QAbstractItemView { background: #29323b; border: 1px solid #56636f; padding: 3px; }
QMenu::item { padding: 5px 20px; }
QMenu::item:selected, QMenuBar::item:selected { background: #315e68; }
QMenuBar::item { background: transparent; padding: 3px 8px; }
QToolTip { color: #ffffff; background: #303e49; border: 1px solid #728392; padding: 4px; }
QDialog { background: #20252b; }
QDialogButtonBox QPushButton { min-width: 78px; min-height: 27px; padding: 4px 12px; }
QMessageBox QLabel { min-width: 290px; }
QScrollBar:vertical { background: #181d22; width: 12px; }
QScrollBar:horizontal { background: #181d22; height: 12px; }
QScrollBar::handle { background: #596975; min-width: 24px; min-height: 24px; border-radius: 4px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QCheckBox::indicator { width: 13px; height: 13px; }
"""
DARK_STYLE = STYLE


class DialogPolishFilter(QObject):
    """Give native popups shared minimum dimensions and place them over their owner."""

    def eventFilter(self, watched, event):
        if isinstance(watched, QDialog) and event.type() == QEvent.Type.Show:
            minimum_width = 440 if isinstance(watched, QInputDialog) else 420
            if isinstance(watched, QMessageBox):
                minimum_width = 420
            watched.setMinimumWidth(max(watched.minimumWidth(), minimum_width))
            watched.setMinimumHeight(max(watched.minimumHeight(), 160))
            watched.setSizeGripEnabled(True)
            self._center(watched)
        return False

    @staticmethod
    def _center(dialog):
        if not dialog.isVisible() or not dialog.parentWidget():
            return
        parent = dialog.parentWidget()
        frame = dialog.frameGeometry()
        frame.moveCenter(parent.frameGeometry().center())
        screen = QGuiApplication.screenAt(parent.frameGeometry().center())
        if screen:
            area = screen.availableGeometry()
            if frame.left() < area.left():
                frame.moveLeft(area.left())
            if frame.right() > area.right():
                frame.moveRight(area.right())
            if frame.top() < area.top():
                frame.moveTop(area.top())
            if frame.bottom() > area.bottom():
                frame.moveBottom(area.bottom())
        dialog.move(frame.topLeft())


def apply_theme(app):
    """Style parentless dialogs and native controls as well as the main window."""
    from PySide6.QtGui import QPalette
    app.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in ((QPalette.ColorRole.Window, "#20252b"),
                        (QPalette.ColorRole.Base, "#181d22"),
                        (QPalette.ColorRole.AlternateBase, "#29323b"),
                        (QPalette.ColorRole.Button, "#2b333c"),
                        (QPalette.ColorRole.Text, "#e4e9ee"),
                        (QPalette.ColorRole.WindowText, "#e4e9ee"),
                        (QPalette.ColorRole.ButtonText, "#e4e9ee"),
                        (QPalette.ColorRole.Highlight, "#315e68"),
                        (QPalette.ColorRole.HighlightedText, "#ffffff")):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
    dialog_filter = DialogPolishFilter(app)
    app.installEventFilter(dialog_filter)
    app._docver_dialog_filter = dialog_filter
