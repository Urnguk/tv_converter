param([Parameter(Mandatory=$true)][string]$ToolsFolder)
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path $PSScriptRoot -Parent
$BuildPython = Join-Path $ProjectRoot '.build-venv\Scripts\python.exe'
py -3 -m venv (Join-Path $ProjectRoot '.build-venv')
if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is needed on the build machine.' }
& $BuildPython -m pip install -r (Join-Path $ProjectRoot 'requirements-build.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& $BuildPython (Join-Path $PSScriptRoot 'build.py') --tools $ToolsFolder
if ($LASTEXITCODE -ne 0) { throw 'Build failed.' }
& (Join-Path $ProjectRoot '..\releases\tv_converter_1.3\tv_converter_1.3.exe') --self-test-tools
if ($LASTEXITCODE -ne 0) { throw 'Bundled tool check failed.' }
Write-Host 'Distribute the complete releases\tv_converter_1.3 folder, not only its EXE.'
