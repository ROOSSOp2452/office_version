$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
$title = 'Uninstall Folio History'
$answer = [Windows.Forms.MessageBox]::Show(
    'Remove Folio History for this account? Your documents and history will be kept.',
    $title, 'OKCancel')
if ($answer -ne 'OK') { exit 0 }

try {
    $root = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Programs\FolioHistory'
    if ([IO.Path]::GetFullPath($PSScriptRoot) -ne [IO.Path]::GetFullPath($root)) {
        throw 'Run the installed uninstaller from Windows Settings.'
    }
    $folders = @(Get-ChildItem -LiteralPath $root -Directory | Where-Object {
        $_.Name -match '^app-[0-9a-f]{32}$'
    })
    foreach ($folder in $folders) {
        $exe = Join-Path $folder.FullName 'FolioHistory.exe'
        if (Get-Process -Name FolioHistory -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }) {
            throw 'Close Folio History, then try uninstalling again.'
        }
    }
    foreach ($folder in $folders) {
        Remove-Item -LiteralPath $folder.FullName -Recurse -Force
    }
    $shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'Folio History.lnk'
    $entry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\FolioHistory'
    foreach ($item in @($shortcut, 'HKCU:\Software\Classes\foliohistory')) {
        if (Test-Path -LiteralPath $item) { Remove-Item -LiteralPath $item -Recurse -Force }
    }
    Remove-Item -LiteralPath $entry -Recurse -Force
    Remove-Item -LiteralPath $PSCommandPath -Force
    if (-not (Get-ChildItem -LiteralPath $root -Force)) { [IO.Directory]::Delete($root) }
} catch {
    [void][Windows.Forms.MessageBox]::Show($_.Exception.Message, $title)
    exit 1
}
