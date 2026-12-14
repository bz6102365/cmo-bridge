# CMO Adjutant - build the injected bridge DLL, attach it, run a self-test.
param(
    [string]$GameDir = "",
    [switch]$NoInject
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $GameDir) {
    $candidates = @(
        (Join-Path ${env:ProgramFiles(x86)} "Steam\steamapps\common\Command - Modern Operations"),
        (Join-Path $env:ProgramFiles "Steam\steamapps\common\Command - Modern Operations")
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { $GameDir = $c; break }
    }
    if (-not $GameDir) {
        throw "CMO game dir not found; pass -GameDir '...\Command - Modern Operations'"
    }
}
$src = Join-Path $root "native\src"
$build = Join-Path $root "build"
New-Item -ItemType Directory -Force -Path $build | Out-Null

Write-Host "[1/3] locating MSVC ..." -ForegroundColor Cyan
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path $vswhere)) { throw "vswhere not found; install Visual Studio or edit this script" }
$vsPath = & $vswhere -latest -products * -property installationPath
if (-not $vsPath) { throw "no Visual Studio installation found" }
$vcvars = Join-Path $vsPath "VC\Auxiliary\Build\vcvars64.bat"
if (-not (Test-Path $vcvars)) { throw "vcvars64.bat not found under $vsPath" }
Write-Host "      $vcvars"

Write-Host "[2/3] compiling cmo_bridge.dll ..." -ForegroundColor Cyan
$bat = @"
@echo off
call "$vcvars" >nul
cd /d "$src"
cl /nologo /LD /O2 /MT /D_USRDLL /D_WINDLL bridge.c /Fe:"$build\cmo_bridge.dll" /link /MACHINE:X64 user32.lib
exit /b %ERRORLEVEL%
"@
$batPath = Join-Path $build "build_tmp.bat"
Set-Content -Path $batPath -Value $bat -Encoding ASCII
& cmd.exe /c $batPath
if ($LASTEXITCODE -ne 0) { throw "compile failed ($LASTEXITCODE)" }
Remove-Item $batPath -ErrorAction SilentlyContinue
Get-Item (Join-Path $build "cmo_bridge.dll") | Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize | Out-String | Write-Host

if ($NoInject) { Write-Host "skipped injection (-NoInject)" -ForegroundColor Yellow; return }

Write-Host "[3/3] attaching to Command.exe ..." -ForegroundColor Cyan
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) {
    $bundled = Join-Path $env:USERPROFILE ".dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
    if (Test-Path $bundled) { $py = Get-Item $bundled }
    else { $py = Get-Command python3 -ErrorAction SilentlyContinue }
}
if (-not $py) { throw "python not found on PATH" }
& $py.Source (Join-Path $root "python\cmo_inject.py") inject
Start-Sleep -Seconds 2
& $py.Source (Join-Path $root "python\cmo_mcp.py") --selftest
Write-Host "done. bridge log: $env:TEMP\cmo_bridge.log" -ForegroundColor Green