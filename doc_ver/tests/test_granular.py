from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Font
from pptx import Presentation
from folio.office_diff import compare_file
from folio.text_diff import spans, html_diff
from folio.word_preview import markup, parse
from folio.merging import merge_package, merge_text
from folio.configuration import data_directory
from folio.graph_format import node, identity


def saved(document):
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


class GranularTests(unittest.TestCase):
    def test_word_highlights_replacement_only_and_escapes_markup(self):
        old = 'The project will be completed on Monday.'
        new = old.replace('Monday', 'Friday')
        left, right = spans(old, new)
        self.assertEqual([s for s, changed in left if changed], ['Monday'])
        self.assertEqual([s for s, changed in right if changed], ['Friday'])
        self.assertEqual(''.join(s for s, _ in left), old)
        self.assertNotIn('<script>', html_diff('', '<script>', True))
        self.assertEqual(spans('cat', 'cut', True)[1], [('c', False), ('u', True), ('t', False)])

    def test_word_table_cell(self):
        document = Document()
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = 'Monday'
        old = saved(document)
        table.cell(0, 0).text = 'Friday'
        rows = compare_file('memo.docx', old, saved(document))
        self.assertEqual([r[1:] for r in rows if r[1] == 'Table cell'],
                         [['Table cell', 'Table 1, row 1, column 1', 'Monday', 'Friday']])

    def test_word_table_preview_handles_single_character_cells(self):
        document = Document()
        cell = document.add_table(rows=1, cols=1).cell(0, 0)
        cell.text = 'A'
        before = parse(saved(document))
        cell.text = 'B'
        after = parse(saved(document))
        html, _ = markup(before, after)
        self.assertIn('A', html[0])
        self.assertIn('B', html[1])

    def test_excel_value_and_format_are_separate(self):
        book = Workbook()
        sheet = book.active
        sheet['A1'] = '=1+2'
        sheet['B1'] = 'unchanged'
        old = saved(book)
        sheet['A1'] = '=1+3'
        rows = compare_file('budget.xlsx', old, saved(book))
        self.assertEqual([r[2] for r in rows if r[1] == 'Cell'], ['Sheet!A1'])
        self.assertFalse(any(r[1] == 'Cell formatting' for r in rows))
        old = saved(book)
        sheet['B1'].font = Font(bold=True)
        rows = compare_file('budget.xlsx', old, saved(book))
        self.assertFalse(any(r[1] == 'Cell' for r in rows))
        self.assertEqual([r[2] for r in rows if r[1] == 'Cell formatting'], ['Sheet!B1'])

    def test_slide_word(self):
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = 'Ready on Monday'
        old = saved(deck)
        slide.shapes.title.text = 'Ready on Friday'
        rows = compare_file('deck.pptx', old, saved(deck))
        text = [r for r in rows if r[1] == 'Text']
        self.assertEqual(len(text), 1)
        self.assertEqual([s for s, changed in spans(*text[0][3:])[1] if changed], ['Friday'])
        self.assertFalse(any(r[1] == 'Slide' for r in rows))

    def test_merge_independent_words_and_conflict(self):
        self.assertEqual(merge_text('red car on Monday', 'blue car on Monday', 'red car on Friday'), 'blue car on Friday')
        self.assertIsNone(merge_text('Monday', 'Friday', 'Sunday'))
        document = Document()
        paragraph = document.add_paragraph('red car on Monday')
        base = saved(document)
        paragraph.runs[0].text = 'blue car on Monday'
        ours = saved(document)
        paragraph.runs[0].text = 'red car on Friday'
        merged = merge_package('memo.docx', base, ours, saved(document))
        self.assertEqual(Document(BytesIO(merged)).paragraphs[0].text, 'blue car on Friday')

    def test_legacy_store_reused_and_new_profile_branded(self):
        with TemporaryDirectory() as temp, patch.dict('os.environ', {}, clear=True):
            root = Path(temp)
            self.assertEqual(data_directory(root), root / 'Doc-Ver')
            (root / 'FolioHistory').mkdir()
            self.assertEqual(data_directory(root), root / 'FolioHistory')

    def test_legacy_commit_identity_preserved(self):
        old = dict(message='First', description='', date='2026-12-06', parents=[], files={})
        self.assertEqual(identity(node('First', '', '2026-12-06', [], {})), identity(old))
        self.assertNotEqual(identity(node('First', '', '2026-12-06', [], {}, 'Writer', 'w@example.com')), identity(old))

    def test_credential_migration_writes_before_removing_legacy(self):
        from folio import session
        with patch.object(session, 'credentials') as credentials:
            vault = credentials.return_value
            vault.get_password.side_effect = [None, 'legacy-token']
            self.assertEqual(session.refresh_token('https://docver.test'), 'legacy-token')
            vault.set_password.assert_called_once_with('Doc-Ver', 'https://docver.test', 'legacy-token')
            vault.delete_password.assert_called_once_with('Folio History', 'https://docver.test')
            vault.reset_mock()
            vault.get_password.side_effect = [None, 'legacy-token']
            vault.set_password.side_effect = RuntimeError('vault locked')
            with self.assertRaises(RuntimeError):
                session.refresh_token('https://docver.test')
            vault.delete_password.assert_not_called()
