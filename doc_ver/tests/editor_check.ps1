param([Parameter(Mandatory)][string]$DocumentPath, [string]$ProgId = 'Word.Application', [switch]$Verify)
$ErrorActionPreference = 'Stop'
$editor = New-Object -ComObject $ProgId
try {
    if ([IO.Path]::GetExtension($DocumentPath) -eq '.xlsx') {
        $editor.Visible = $false
        $editor.DisplayAlerts = $false
        $book = $editor.Workbooks.Open($DocumentPath)
        try {
            $cell = $book.Worksheets.Item(1).Range('A1')
            if ($Verify) {
                if ($cell.Value2 -ne 'Original text') { throw 'Restored spreadsheet differs' }
            } else {
                $cell.Value2 = 'Editor revision'
                $book.Save()
            }
        } finally { $book.Close($false) }
        return
    }
    if ([IO.Path]::GetExtension($DocumentPath) -eq '.pptx') {
        $slides = $editor.Presentations.Open($DocumentPath, 0, 0, 0)
        try {
            $title = $slides.Slides.Item(1).Shapes.Title.TextFrame.TextRange
            if ($Verify) {
                if ($title.Text -ne 'Original text') { throw 'Restored presentation differs' }
            } else {
                $title.Text = 'Editor revision'
                $slides.Save()
            }
        } finally { $slides.Close() }
        return
    }
    $editor.Visible = $false
    $editor.DisplayAlerts = 0
    $doc = $editor.Documents.Open($DocumentPath)
    try {
        if ($Verify) {
            if ($doc.Content.Text -notmatch 'Original text' -or $doc.Content.Text -match 'Editor revision') {
                throw 'Restored contents differ'
            }
        } else {
            $doc.Paragraphs.Last.Range.InsertBefore('Editor revision')
            $doc.Save()
        }
    } finally { $doc.Close(0) }
} finally { $editor.Quit() }
