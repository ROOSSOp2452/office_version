"""Lazy page/slide preview inside the existing comparison panel."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from collections import OrderedDict
from PySide6.QtCore import Qt, QTimer, QRectF, QSizeF
from PySide6.QtGui import QColor, QPen, QBrush, QPixmap, QImage, QPainter, QTextDocument, QFont, QTextOption
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QCheckBox, QLabel, QSplitter, QGraphicsView, QGraphicsScene, QPushButton
from .comparison import COLORS, category

_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="office-preview")


def prepare(suffix, before, after):
    if suffix == ".pptx":
        from .powerpoint import parse, match, compare
        books = [parse(data) for data in (before, after)]
        # Historical records may use the earlier slide-number row schema.
        # Always derive preview highlights from the actual immutable versions.
        books[1]["comparison"] = compare(before, after, parsed=books)
        return books, match(books[0]["slides"], books[1]["slides"])
    from .word_preview import parse, markup
    books = [parse(data) for data in (before, after)]
    html, changes = markup(*books)
    return books, (html, changes)


class OfficeView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.future = None
        self.cache = OrderedDict()
        self.documents = []
        self.units = []
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.selector = QComboBox()
        self.selector.currentIndexChanged.connect(self.render)
        bar.addWidget(self.selector, 1)
        for title, step in (("Previous change", -1), ("Next change", 1)):
            control = QPushButton(title)
            control.clicked.connect(lambda checked=False, d=step: self.navigate(d))
            bar.addWidget(control)
        self.unchanged = QCheckBox("Show unchanged")
        self.unchanged.setChecked(True)
        self.unchanged.toggled.connect(self.populate)
        bar.addWidget(self.unchanged)
        self.filter = QComboBox()
        self.filter.addItems(["All changes", *COLORS])
        self.filter.currentTextChanged.connect(self.populate)
        bar.addWidget(self.filter)
        layout.addLayout(bar)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.info)
        split = QSplitter()
        self.views = []
        for title in ("Original", "Modified"):
            pane = QWidget()
            column = QVBoxLayout(pane)
            column.addWidget(QLabel(title))
            view = QGraphicsView()
            view.setScene(QGraphicsScene(view))
            column.addWidget(view)
            split.addWidget(pane)
            self.views.append(view)
        layout.addWidget(split, 1)
        layout.addWidget(QLabel("Green: added · Red: deleted · Yellow: modified · Blue: moved · Purple: formatting"))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)

    def display(self, suffix, before, after, changes):
        key = (suffix, sha256(before or b"").digest(), sha256(after or b"").digest())
        self.suffix, self.changes = suffix, changes
        self.key = key
        self.units = []
        self.selector.clear()
        for view in self.views:
            view.scene().clear()
        self.info.setText("Preparing document preview…")
        if self.future:
            self.future.cancel()
        if key in self.cache:
            self.future = None
            self.ready(self.cache[key])
        else:
            self.future = _workers.submit(prepare, suffix, before, after)
            self.timer.start(50)

    def poll(self):
        if not self.future or not self.future.done():
            return
        self.timer.stop()
        future, self.future = self.future, None
        try:
            result = future.result()
            self.cache[self.key] = result
            while len(self.cache) > 2:
                self.cache.popitem(last=False)
            self.ready(result)
        except Exception as error:
            self.info.setText(f"Preview unavailable: {error}. Review the change details below. Encrypted or damaged files cannot be rendered.")

    def ready(self, result):
        self.books, payload = result
        self.units = []
        if self.suffix == ".pptx":
            self.changes = self.books[1]["comparison"]
            for i, j, moved in payload:
                n = j+1 if j is not None else i+1
                rows = [r for r in self.changes if r[2] == f"Slide {n}" or r[2].startswith(f"Slide {n},")]
                kinds = {category(r) for r in rows}
                self.units.append((i, j, kinds))
            self.info.setText("Structural slide preview preserves element positions and slide size. Theme effects, grouped shapes, charts, diagrams, backgrounds, animations and transitions may not render faithfully; inspect change and package details. Speaker notes are compared in details.")
        else:
            html, changes = payload
            self.documents = []
            page_kinds = []
            for side, book in enumerate(self.books):
                doc = QTextDocument()
                doc.setDefaultFont(QFont("Calibri", 12))
                doc.setDefaultStyleSheet("body { color: #20252b; background-color: #ffffff; }")
                doc.setDocumentMargin(book["margin"])
                doc.setPageSize(QSizeF(book["width"], book["height"]))
                doc.setHtml(html[side])
                doc.documentLayout().documentSize()
                self.documents.append(doc)
                kinds = {}
                block, index = doc.begin(), 0
                while block.isValid():
                    layout = block.layout()
                    kind = changes[side].get(index, (None, None, None))[2]
                    if kind:
                        for line_index in range(layout.lineCount()):
                            y = layout.position().y() + layout.lineAt(line_index).y()
                            kinds.setdefault(int(y // book["height"]), set()).add(kind)
                    block = block.next()
                    index += 1
                page_kinds.append(kinds)
            for page in range(max(d.pageCount() for d in self.documents)):
                self.units.append((page if page < self.documents[0].pageCount() else None,
                                   page if page < self.documents[1].pageCount() else None,
                                   page_kinds[0].get(page, set()) | page_kinds[1].get(page, set())))
            self.info.setText(" ".join(dict.fromkeys(w for b in self.books for w in b["warnings"])))
        self.populate()

    def populate(self):
        self.selector.blockSignals(True)
        self.selector.clear()
        self.visible_units = []
        selected = self.filter.currentText()
        for index, (i, j, kinds) in enumerate(self.units):
            if not kinds and not self.unchanged.isChecked():
                continue
            if selected != "All changes" and selected not in kinds:
                continue
            self.visible_units.append(index)
            label = "Slide" if self.suffix == ".pptx" else "Preview page"
            self.selector.addItem(f"{label} {i+1 if i is not None else '–'} → {j+1 if j is not None else '–'} — {', '.join(sorted(kinds)) if kinds else 'No changes'}")
        self.selector.blockSignals(False)
        first_changed = next((index for index, unit in enumerate(self.visible_units)
                              if self.units[unit][2]), 0)
        self.selector.setCurrentIndex(first_changed)
        self.render(first_changed)

    def navigate(self, step):
        count = self.selector.count()
        for offset in range(1, count+1):
            index = (self.selector.currentIndex()+step*offset) % count
            if self.units[self.visible_units[index]][2]:
                self.selector.setCurrentIndex(index)
                break

    def render(self, index):
        for view in self.views:
            view.scene().clear()
        if index < 0 or index >= len(getattr(self, "visible_units", [])):
            return
        i, j, kinds = self.units[self.visible_units[index]]
        for side, number in enumerate((i, j)):
            view, book = self.views[side], self.books[side]
            scene = view.scene()
            if number is None:
                scene.addText("Not present in this version")
                continue
            width, height = book["width"], book["height"]
            scene.setSceneRect(0, 0, width, height)
            background = book["slides"][number].get("background_color", "#ffffff") if self.suffix == ".pptx" else "#ffffff"
            scene.addRect(0, 0, width, height, QPen(Qt.PenStyle.NoPen), QBrush(QColor(background)))
            if self.suffix == ".pptx":
                slide = book["slides"][number]
                target = j+1 if j is not None else i+1
                for element in slide["elements"]:
                    rows = [r for r in self.changes if r[2] == f"Slide {target}, shape {element['id']}"]
                    kind = category(rows[0]) if rows else None
                    x, y, w, h = (element[k] for k in ("x", "y", "width", "height"))
                    rect = scene.addRect(0, 0, w, h, QPen(QColor(COLORS.get(kind, "#d0d7de")), 3), QBrush(Qt.BrushStyle.NoBrush))
                    rect.setPos(x, y)
                    rect.setTransformOriginPoint(w/2, h/2)
                    rect.setRotation(element["rotation"])
                    rect.setToolTip("\n".join(" | ".join(r[:3]) for r in rows) or element["name"])
                    if element["image"]:
                        pixmap = QPixmap()
                        pixmap.loadFromData(element["image"])
                        picture = scene.addPixmap(pixmap.scaled(max(1, int(w)), max(1, int(h)), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
                        picture.setParentItem(rect)
                    if element["text"]:
                        text = scene.addText("")
                        text.setParentItem(rect)
                        text.setTextWidth(w)
                        font = QFont(element.get("font_name") or "Aptos")
                        font.setPointSizeF(max(12.0, element.get("font_size", 18.0) * 1.2))
                        text.setFont(font)
                        text.setDefaultTextColor(QColor(element.get("text_color", "#20252b")))
                        text_option = QTextOption()
                        text_option.setAlignment({"center": Qt.AlignmentFlag.AlignHCenter,
                                                  "right": Qt.AlignmentFlag.AlignRight,
                                                  "justify": Qt.AlignmentFlag.AlignJustify}.get(
                                                      element.get("alignment", "left"), Qt.AlignmentFlag.AlignLeft))
                        text.document().setDefaultTextOption(text_option)
                        text_change = next((r for r in rows if r[1] == "Text"), None)
                        if text_change:
                            from .text_diff import html_diff
                            text.setHtml(html_diff(*text_change[3:], bool(side),
                                                   foreground=element.get("text_color", "#20252b")))
                        else:
                            text.setPlainText(element["text"])
            else:
                doc = self.documents[side]
                image = QImage(int(width), int(height), QImage.Format.Format_ARGB32)
                image.fill(QColor("white"))
                painter = QPainter(image)
                painter.translate(0, -number*height)
                doc.drawContents(painter, QRectF(0, number*height, width, height))
                painter.end()
                scene.addPixmap(QPixmap.fromImage(image))
                block, line_number = doc.begin(), 0
                while block.isValid():
                    layout = block.layout()
                    for k in range(layout.lineCount()):
                        line = layout.lineAt(k)
                        y = layout.position().y()+line.y()
                        if number*height <= y < (number+1)*height:
                            line_number += 1
                            label = scene.addText(str(line_number), QFont("Consolas", 8))
                            label.setDefaultTextColor(QColor("#57606a"))
                            label.setPos(4, y-number*height)
                    block = block.next()
            view.fitInView(scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for view in self.views:
            view.fitInView(view.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
