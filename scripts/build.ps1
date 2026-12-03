param([switch]$DebugBuild)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$buildDir = Join-Path $projectRoot 'build'
New-Item -ItemType Directory -Path $buildDir -Force | Out-Null
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
if (!(Test-Path -LiteralPath $vswhere)) { throw 'Visual Studio Build Tools were not found.' }
$vsPath = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$vsPath) { throw 'Install the Visual Studio C++ build tools (includes the C compiler).' }
$devShell = Join-Path $vsPath 'Common7\Tools\Launch-VsDevShell.ps1'
& $devShell -Arch amd64 -HostArch amd64 -SkipAutomaticLocation | Out-Null
$sources = @(Get-ChildItem -LiteralPath (Join-Path $projectRoot 'src') -Filter '*.c' | ForEach-Object FullName)
$options = @('/nologo','/TC','/std:c11','/utf-8','/W4','/LD','/MT','/I', (Join-Path $projectRoot 'include'))
if ($DebugBuild) { $options += @('/Od','/Zi') } else { $options += '/O2' }
Push-Location $buildDir
try {
    & cl @options @sources '/link' '/OUT:os_core.dll'
    if ($LASTEXITCODE -ne 0) { throw "C build failed: $LASTEXITCODE" }
} finally { Pop-Location }
Write-Output "Built: $buildDir\os_core.dll"
