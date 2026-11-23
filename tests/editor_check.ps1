param([Parameter(Mandatory)][string]$DocumentPath, [string]$ProgId = 'Word.Application', [switch]$Verify)
$ErrorActionPreference = 'Stop'
$editor = New-Object -ComObject $ProgId
try {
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
