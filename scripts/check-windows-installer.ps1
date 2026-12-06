param([Parameter(Mandatory=$true)][string]$Installer)
$ErrorActionPreference = 'Stop'
$workspace = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$installerPath = (Resolve-Path -LiteralPath $Installer).Path
if (-not $installerPath.StartsWith($workspace + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Installer must be in this workspace.' }
$entry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{9D8DF6C1-51D0-4514-9491-78A4A6C75B19}_is1'
if (Test-Path -LiteralPath $entry) { throw 'An existing Doc-Ver installation is registered. Use an isolated test account.' }
if (Test-Path -LiteralPath 'HKCU:\Software\Classes\docver') { throw 'An existing desktop link registration exists. Use an isolated test account.' }
$testRoot = Join-Path $workspace ('build_work\installer-check-' + [Guid]::NewGuid().ToString('N'))
$installDir = Join-Path $testRoot 'app'
$profile = Join-Path $testRoot 'profile'
New-Item -ItemType Directory -Path $testRoot,$profile | Out-Null
$sentinel = Join-Path $profile 'preserve.txt'
Set-Content -LiteralPath $sentinel -Value 'preserve history'
$env:DOCVER_HOME = $profile
$env:QT_QPA_PLATFORM = 'offscreen'
function Install-TestCopy {
    $setupArguments = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', ('/DIR="' + $installDir + '"'), '/TASKS=', ('/LOG="' + (Join-Path $testRoot 'install.log') + '"'))
    $process = Start-Process -FilePath $installerPath -ArgumentList $setupArguments -WindowStyle Hidden -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw "Setup failed: $($process.ExitCode)" }
}
Install-TestCopy
$registered = (Get-ItemProperty -LiteralPath $entry).InstallLocation.TrimEnd('\')
if ([IO.Path]::GetFullPath($registered) -ne [IO.Path]::GetFullPath($installDir)) { throw 'Unexpected registered install path; refusing uninstall.' }
$exe = Join-Path $installDir 'Doc-Ver.exe'
$run = Start-Process -FilePath $exe -ArgumentList '--smoke-test' -WindowStyle Hidden -Wait -PassThru
if ($run.ExitCode -ne 0) { throw 'Packaged startup failed.' }
$database = Join-Path $profile 'history.sqlite3'
if (-not (Test-Path -LiteralPath $database)) { throw 'Local history was not initialized.' }
$before = (Get-FileHash -LiteralPath $database).Hash
Install-TestCopy
if ((Get-FileHash -LiteralPath $database).Hash -ne $before) { throw 'Upgrade modified history.' }
$uninstaller = Join-Path $installDir 'unins000.exe'
if (-not [IO.Path]::GetFullPath($uninstaller).StartsWith($testRoot + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Unsafe uninstall path.' }
$removed = Start-Process -FilePath $uninstaller -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' -WindowStyle Hidden -Wait -PassThru
if ($removed.ExitCode -ne 0) { throw 'Uninstall failed.' }
if (Test-Path -LiteralPath $exe) { throw 'Application executable remains after uninstall.' }
if ((Get-FileHash -LiteralPath $database).Hash -ne $before -or -not (Test-Path -LiteralPath $sentinel)) { throw 'User data was not preserved.' }
Write-Output "PASS: install, startup, upgrade, uninstall and preserved history. Evidence: $testRoot"
