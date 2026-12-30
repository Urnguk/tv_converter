param([string]$Destination = 'vendor')
$ErrorActionPreference = 'Stop'
# Keep the known x64 media tools in their private directory. Windows 11 ARM
# runs these child processes under emulation; Python and Qt are native ARM64.
$zip = Join-Path $env:RUNNER_TEMP 'tvconverter-x64-tools.zip'
Invoke-WebRequest 'https://github.com/Urnguk/tv_converter/releases/download/v1.3.5/tv_converter_1.3.5_windows-x86_64.zip' -OutFile $zip
if ((Get-FileHash $zip -Algorithm SHA256).Hash.ToLower() -ne '53d69616374391eeb821b517f3c8d24240607670ca656615c9fae6752fc0862c') { throw 'Media package checksum mismatch' }
$extract = Join-Path $env:RUNNER_TEMP 'tvconverter-x64-tools'
Expand-Archive $zip $extract
$source = Get-ChildItem $extract -Directory -Recurse -Filter vendor | Select-Object -First 1
if (!$source) { throw 'Private media tools missing' }
New-Item -ItemType Directory -Force $Destination | Out-Null
Copy-Item "$($source.FullName)\*" $Destination -Recurse -Force
