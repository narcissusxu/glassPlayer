param(
    [string]$Python = "D:\code\miniforge\pac\envs\sd310\python.exe",
    [switch]$NoClean,
    [switch]$Zip
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python environment not found: $Python (build with the sd310 environment)"
}

foreach ($tool in "ffmpeg", "ffprobe") {
    $target = Join-Path $Root "bin\$tool.exe"
    if (-not (Test-Path -LiteralPath $target)) {
        $command = Get-Command $tool -ErrorAction SilentlyContinue
        if (-not $command) { throw "Missing bin\$tool.exe and $tool was not found on PATH" }
        New-Item -ItemType Directory -Force (Join-Path $Root "bin") | Out-Null
        Copy-Item -LiteralPath $command.Source -Destination $target
    }
}

$icon = Join-Path $Root "assets\glassplayer.ico"
if (-not (Test-Path -LiteralPath $icon)) {
    & $Python tools\make_icon.py
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

& $Python -c "import PySide6, PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "The build environment is missing PySide6 or PyInstaller; see requirements-build.txt."
}

$argsList = @("-m", "PyInstaller", "--noconfirm")
if (-not $NoClean) { $argsList += "--clean" }
$argsList += "glassplayer.spec"

& $Python @argsList
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$exe = Join-Path $Root "dist\GlassPlayer\GlassPlayer.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    throw "PyInstaller did not generate $exe"
}
Write-Host "Build complete: $exe"

if ($Zip) {
    $version = (& $Python -c "import glassplayer; print(glassplayer.__version__)").Trim()
    $zipPath = Join-Path $Root "dist\GlassPlayer-$version-win64.zip"
    if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
    Compress-Archive -Path (Join-Path $Root "dist\GlassPlayer") -DestinationPath $zipPath -CompressionLevel Optimal
    Write-Host "Distribution zip: $zipPath"
}
