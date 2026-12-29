"""Native rendering and interaction checks for the document-focused dark UI."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from unittest import TestCase
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QWidget
from openpyxl import Workbook
from openpyxl.styles import PatternFill
from tests.test_excel import saved
from folio.excel import compare
from folio.excel_view import ExcelView, SheetModel, COLORS
from folio.desktop_style import apply_theme


def fixture():
    book = Workbook()
    sheet = book.active
    sheet.title = 'Budget'
    sheet.append(['Department', 'Budget', 'Status'])
    for row in [('Operations', 12000, 'Approved'), ('Design', 8000, 'Draft'), ('Research', 6000, 'Pending'), ('Support', 3000, 'Open')]:
        sheet.append(row)
    sheet.column_dimensions['A'].width = 22
    before = saved(book)
    sheet['B2'] = 14500
    sheet['C3'] = 'Approved'
    sheet['B4'].fill = PatternFill('solid', fgColor='4472C4')
    sheet['C5'] = None
    sheet['D1'] = 'Owner'
    sheet['D2'] = 'Morgan'
    after = saved(book)
    return before, after, compare(before, after)


class RedesignTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def view(self):
        view = ExcelView(True)
        view.display(*fixture())
        self.addCleanup(view.close)
        return view

    def test_colors_contrast_and_accessible_old_new(self):
        sheet = dict(name='S', rows=4, columns=4, cells={})
        changes = [['Added', 'Cell', 'S!A1', '', 'new'], ['Deleted', 'Cell', 'S!B1', 'old', ''],
                   ['Modified', 'Cell', 'S!C1', 'old', 'new'], ['Modified', 'Cell formatting', 'S!D1', 'a', 'b']]
        model = SheetModel(sheet, changes)
        def lum(color):
            channels = [v/255 for v in (color.red(), color.green(), color.blue())]
            linear = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in channels]
            return sum(a*b for a,b in zip(linear, (.2126,.7152,.0722)))
        backgrounds = []
        for col in range(4):
            index = model.index(0, col)
            bg = model.data(index, Qt.ItemDataRole.BackgroundRole)
            fg = model.data(index, Qt.ItemDataRole.ForegroundRole)
            backgrounds.append(bg.name())
            self.assertGreaterEqual((lum(fg)+.05)/(lum(bg)+.05), 4.5)
            self.assertIn('original', model.data(index, Qt.ItemDataRole.AccessibleTextRole))
            self.assertIn('Revised:', model.data(index, Qt.ItemDataRole.ToolTipRole))
        self.assertEqual(len(set(backgrounds)), 4)
        self.assertEqual(backgrounds[-1], COLORS['Cell formatting'])
        self.assertEqual(model.data(model.index(2, 2), Qt.ItemDataRole.BackgroundRole).name(), '#20252b')

    def test_unified_includes_deletions_and_navigates(self):
        view = self.view()
        view.mode.setCurrentIndex(0)
        self.assertTrue(any(r[0] == 'Deleted' for r in view.unified_model.rows))
        self.assertFalse(view.selection_toggle.isEnabled())
        view.navigate(1)
        self.assertEqual(view.position, 0)
        self.assertTrue(view.unified.currentIndex().isValid())
        view.mode.setCurrentIndex(1)
        self.assertTrue(view.selection_toggle.isEnabled())

    def test_collapsed_filters_chips_search_and_reset(self):
        view = self.view()
        self.assertTrue(view.filters.isHidden())
        view.filter.setCurrentText('Formatting')
        self.assertTrue(all(r[1] == 'Cell formatting' for r in view.filtered_changes()))
        self.assertFalse(view.chips.isHidden())
        view.reset_filters()
        view.search.setText('14500')
        view.refresh_tabs()
        self.assertEqual(len(view.filtered_changes()), 1)
        view.reset_filters()
        self.assertEqual(view.filtered_changes(), view.changes)
        self.assertTrue(view.chips.isHidden())

    def test_row_column_and_sparse_model(self):
        sheet = dict(name='S', rows=1000000, columns=16384, cells={'A1': {'value': 'anchor'}})
        model = SheetModel(sheet, [['Added', 'Row', 'S!2', '', 'row'], ['Deleted', 'Column', 'S!C', 'col', '']])
        self.assertEqual(model.rowCount(), 1000000)
        self.assertEqual(len(model.sheet['cells']), 1)
        self.assertEqual(model.data(model.index(1, 100), Qt.ItemDataRole.BackgroundRole).name(), COLORS['Added'])
        self.assertEqual(model.data(model.index(500, 2), Qt.ItemDataRole.BackgroundRole).name(), COLORS['Deleted'])

    def test_grid_gets_most_of_comparison_space(self):
        view = self.view()
        for width, height in [(960, 640), (1440, 900)]:
            view.resize(width, height)
            view.show()
            self.app.processEvents()
            self.assertLessEqual(view.minimumSizeHint().width(), width)
            self.assertGreater(view.split.height()/view.height(), .75)

    def test_sheet_switch_clears_hidden_rows_and_widths(self):
        book = Workbook()
        book.active['A1'] = 'hidden'
        book.active.row_dimensions[1].hidden = True
        book.active.column_dimensions['A'].width = 40
        book.create_sheet('Visible')['A1'] = 'visible'
        view = ExcelView()
        self.addCleanup(view.close)
        content = saved(book)
        view.display(content, content, [])
        self.assertTrue(view.tables[1].isRowHidden(0))
        view.tabs.setCurrentIndex(1)
        self.assertFalse(view.tables[1].isRowHidden(0))
        self.assertEqual(view.tables[1].columnWidth(0), 96)

    def test_navigate_structural_row_change(self):
        book = Workbook()
        book.active.append(['first', 1])
        book.active.append(['second', 2])
        before = saved(book)
        book.active.append(['third', 3])
        after = saved(book)
        view = ExcelView()
        self.addCleanup(view.close)
        view.display(before, after, compare(before, after))
        view.filter.setCurrentText('Added')
        view.navigate(1)
        self.assertEqual(view.tables[1].currentIndex().row(), 2)

    def test_popups_get_shared_size_grip_and_parent_placement(self):
        parent = QWidget()
        parent.setGeometry(100, 100, 800, 600)
        parent.show()
        self.addCleanup(parent.close)
        dialog = QDialog(parent)
        dialog.setMinimumSize(120, 80)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        self.assertGreaterEqual(dialog.minimumWidth(), 420)
        self.assertTrue(dialog.isSizeGripEnabled())
        self.assertEqual(dialog.frameGeometry().center(), parent.frameGeometry().center())
