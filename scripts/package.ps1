$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Create .venv and install PyInstaller first; see README.' }
Push-Location $projectRoot
try {
    if (Test-Path -LiteralPath 'dist\OSLab\data\disk') { throw 'The existing package contains a user disk. Back up or move dist/OSLab before rebuilding.' }
    $binaryArgument = (Join-Path $projectRoot 'build\os_core.dll') + ';.'
    $modulePath = Join-Path $projectRoot 'gui'
    & $python -m PyInstaller --noconfirm --windowed --onedir --name OSLab --contents-directory _internal --paths $modulePath --hidden-import bridge --add-binary $binaryArgument --distpath dist --workpath build\package --specpath build gui\app.py
    if ($LASTEXITCODE -ne 0) { throw 'Packaging failed.' }
    Copy-Item -LiteralPath 'README.md' -Destination 'dist\OSLab\README.md'
    Copy-Item -LiteralPath 'docs\使用说明.txt' -Destination 'dist\OSLab\使用说明.txt'
    Write-Output "Portable application: $projectRoot\dist\OSLab\OSLab.exe"
} finally { Pop-Location }
