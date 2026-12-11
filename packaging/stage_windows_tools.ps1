param([string]$Destination = 'vendor')
$ErrorActionPreference = 'Stop'
$Destination = [System.IO.Path]::GetFullPath($Destination)
New-Item -ItemType Directory -Force $Destination | Out-Null
# Chocolatey verifies the upstream installer/archive checksums.
choco install ffmpeg mkvtoolnix --yes --no-progress --limit-output
if ($LASTEXITCODE -ne 0) { throw 'Media tool installation failed.' }
$ffmpeg = Get-ChildItem "$env:ChocolateyInstall\lib\ffmpeg\tools" -Filter ffmpeg.exe -Recurse |
    Select-Object -First 1
if (!$ffmpeg) { throw 'Could not locate the real ffmpeg.exe (not the Chocolatey shim).' }
$bin = $ffmpeg.Directory.FullName
Copy-Item "$bin\*" $Destination -Recurse -Force
$mkv = Join-Path $env:ProgramFiles 'MKVToolNix'
if (!(Test-Path "$mkv\mkvmerge.exe")) { throw 'Could not locate installed MKVToolNix.' }
Copy-Item "$mkv\*" $Destination -Recurse -Force
# Retain the accompanying FFmpeg notices/docs as well as MKVToolNix's full folder.
$notices = Join-Path $Destination 'ffmpeg-distribution'
New-Item -ItemType Directory -Force $notices | Out-Null
Get-ChildItem $ffmpeg.Directory.Parent.FullName | Where-Object { $_.Name -ne 'bin' } |
    Copy-Item -Destination $notices -Recurse -Force
foreach ($name in @('ffmpeg.exe','ffprobe.exe','mkvmerge.exe')) {
    if (!(Test-Path (Join-Path $Destination $name))) { throw "Missing $name" }
}
