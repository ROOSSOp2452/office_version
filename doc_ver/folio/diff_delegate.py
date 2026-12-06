"""Paint only changed tokens; paragraph context retains a neutral background."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QTextDocument, QPalette
from PySide6.QtWidgets import QStyledItemDelegate, QStyle, QStyleOptionViewItem
from .text_diff import html_diff


class DiffDelegate(QStyledItemDelegate):
    characters = False
    dark = False

    def document(self, option, index):
        model = index.model()
        source, _, _, marker, content = model.lines[index.row()]
        doc = QTextDocument()
        doc.setDefaultFont(option.font)
        if marker == "@@":
            doc.setPlainText(content)
        else:
            _, _, _, before, after = model.rows[source]
            markup = html_diff(before, after, marker == "+", self.characters)
            if self.dark:
                markup = markup.replace('#24292f', '#e6edf3').replace('#acf2bd', '#196c2e').replace('#ffb8b0', '#8e252a')
            doc.setHtml(markup)
        doc.setTextWidth(max(40, option.rect.width() - 8))
        return doc

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        doc = self.document(option, index)
        painter.save()
        painter.setClipRect(option.rect)
        painter.translate(option.rect.left() + 4, option.rect.top())
        doc.drawContents(painter)
        painter.restore()

    def sizeHint(self, option, index):
        doc = self.document(option, index)
        return QSize(int(doc.idealWidth()) + 8, int(doc.size().height()) + 4)
