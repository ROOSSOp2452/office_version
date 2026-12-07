"""Headless Chromium integration check for the spreadsheet DOM and controls."""
import json
import os
from pathlib import Path
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineWidgets import QWebEngineView

root = Path(__file__).resolve().parents[1]
app = QApplication([])
view = QWebEngineView()
view.resize(1100, 800)
view.show()
result = []
sheet = dict(name="Budget", rows=10000, columns=100, heights={}, widths={}, merges=["D1:F2"],
             cells={"B5": dict(value="1500", raw="1500"), "B10000": dict(value="Far", raw="Far")})
old = dict(sheet, cells={"B5": dict(value="1000", raw="1000")})
payload = dict(before=dict(sheets=[old], warnings=[]), after=dict(sheets=[sheet], warnings=[]),
               changes=[["Modified", "Cell", "Budget!B5", "1000", "1500"]])
html = '''<html><head><style>CSS</style></head><body>
<script type="application/json" id="excel-data">DATA</script><div id="excel-viewer">
<select id="excel-mode"><option value="unified">Unified</option><option value="split">Split</option></select>
<button id="excel-previous"></button><button id="excel-next"></button>
<select id="excel-scope"><option>Cells</option><option>Workbook</option></select><input id="excel-range"><button id="excel-select"></button>
<div id="excel-warning"></div><pre id="excel-detail"></pre><div id="excel-panes"><div class="excel-scroll" id="excel-old"><div class="excel-canvas"></div></div><div class="excel-scroll" id="excel-new"><div class="excel-canvas"></div></div></div>
<div id="excel-tabs"></div><div id="excel-selection"></div><input id="excel-selected"><form id="excel-action" data-restore="true"><input id="excel-restore-scope"><input id="excel-restore-sheet"><input id="excel-restore-range"></form></div><script>JS</script></body></html>'''
html = html.replace("CSS", (root / "user/static/user/excel.css").read_text()).replace("DATA", json.dumps(payload)).replace("JS", (root / "user/static/user/excel.js").read_text())


def finish(value):
    result.append(json.loads(value))
    app.quit()


def loaded(ok):
    if not ok:
        print("Browser load failed", view.url().toString()[:100])
        app.quit()
        return
    script = '''(() => {
      document.getElementById('excel-next').click();
      document.getElementById('excel-range').value='B5';document.getElementById('excel-select').click();
      const mode=document.getElementById('excel-mode');mode.value='split';mode.dispatchEvent(new Event('change'));
      document.getElementById('excel-action').dispatchEvent(new Event('submit',{cancelable:true}));
      return JSON.stringify({cells:document.querySelectorAll('.excel-cell').length, detail:document.getElementById('excel-detail').textContent,
        selected:document.getElementById('excel-selected').value, oldVisible:document.getElementById('excel-old').style.display,
        tabs:document.getElementById('excel-tabs').textContent, restore:document.getElementById('excel-restore-sheet').value+'!'+document.getElementById('excel-restore-range').value});
    })()'''
    QTimer.singleShot(200, lambda: view.page().runJavaScript(script, finish))


view.loadFinished.connect(loaded)
view.page().loadingChanged.connect(lambda info: print(info.errorString()) if info.errorCode() else None)
from tempfile import TemporaryDirectory
temporary = TemporaryDirectory()
page = Path(temporary.name) / "excel.html"
page.write_text(html, encoding="utf-8")
view.load(QUrl.fromLocalFile(str(page)))
QTimer.singleShot(15000, app.quit)
app.exec()
assert result, "Browser did not finish"
assert 0 < result[0]["cells"] < 2000, result
assert "Budget!B5" in result[0]["detail"], result
assert result[0]["selected"] == "[0]", result
assert result[0]["oldVisible"] == "block", result
assert "Budget (1)" in result[0]["tabs"], result
assert result[0]["restore"] == "Budget!B5", result
print("Chromium spreadsheet check passed: viewport rendering, tabs, navigation, range selection, comparison mode.")
view.close()
