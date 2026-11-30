$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path $py)) { $py = 'python' }

Write-Host '[1/3] Rebuilding flagship icons and LISA 2D portrait rig...'
& $py (Join-Path $root 'scripts\build_icons.py')
& $py (Join-Path $root 'scripts\build_lisa_rig.py')

Write-Host '[2/3] Building LISA-V1.0.2-win64.exe via PyInstaller...'
New-Item -ItemType Directory -Force -Path (Join-Path $root 'dist') | Out-Null
& $py -m PyInstaller --noconfirm --clean --distpath (Join-Path $root 'dist') --workpath (Join-Path $root 'build\pyinstaller_win') (Join-Path $root 'packaging\windows\lisa_v1.spec')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }

$exe = Join-Path $root 'dist\LISA-V1.0.2-win64.exe'
if (!(Test-Path $exe)) { throw "Expected executable missing: $exe" }

Write-Host '[3/3] Smoke-testing built Windows executable...'
$smokeDir = Join-Path $root 'build\win_smoke'
New-Item -ItemType Directory -Force -Path $smokeDir | Out-Null
$proc = Start-Process -FilePath $exe -ArgumentList @('--smoke-test', '--data-dir', $smokeDir) -Wait -PassThru -NoNewWindow
if ($proc.ExitCode -ne 0) { throw "Windows executable smoke test failed (exit code $($proc.ExitCode))." }

Write-Host "Built and verified: $exe"
