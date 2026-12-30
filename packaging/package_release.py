"""Package native builds with sources and record checksums for GitHub Releases."""
import argparse
import tarfile
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tv_converter import __version__

p = argparse.ArgumentParser()
p.add_argument('--dist', type=Path, required=True)
p.add_argument('--output', type=Path, default=ROOT/'release-assets')
p.add_argument('--platform', choices=['macos-arm64','macos-x86_64','windows-x86_64','windows-arm64','linux-x86_64'], required=True)
p.add_argument('--server',action='store_true')
a = p.parse_args()
a.output.mkdir(parents=True, exist_ok=True)
name = 'TVConverterServer' if a.server else 'TVConverter'
extension = '.tar.gz' if a.platform.startswith('linux') else '.zip'
profile='server_' if a.server else ''
archive = a.output/f'tv_converter_{profile}{__version__}_{a.platform}{extension}'
if a.platform.startswith('macos'):
    if a.server:
        # Keep the 1.3.6 server folder/executable layout updateable, while the
        # contained .app is also usable on its own in Applications.
        with tempfile.TemporaryDirectory(dir=a.output) as temp:
            folder=Path(temp)/name;folder.mkdir()
            shutil.copytree(a.dist/(name+'.app'),folder/(name+'.app'),symlinks=True)
            launcher=folder/name
            launcher.write_text('#!/bin/sh\napp_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\nexec "$app_dir/TVConverterServer.app/Contents/MacOS/TVConverterServer" "$@"\n')
            launcher.chmod(0o755)
            # Finder should show the app, not the legacy command-line shim.
            finder_info=bytearray(32);finder_info[8:10]=(0x4000).to_bytes(2,'big')
            subprocess.run(['/usr/bin/xattr','-wx','com.apple.FinderInfo',finder_info.hex(),str(launcher.resolve())],check=True)
            shutil.copy2(ROOT/'SERVER.md',folder/'SERVER.md')
            subprocess.run(['ditto','-c','-k','--sequesterRsrc','--keepParent',str(folder),str(archive.resolve())],check=True)
    else:
        subprocess.run(['ditto','-c','-k','--sequesterRsrc','--keepParent',str(a.dist/(name+'.app')),str(archive)],check=True)
else:
    folder = a.dist/name
    shutil.copy2(ROOT/'README.md',folder/'README.md')
    shutil.copy2(ROOT/'SERVER.md',folder/'SERVER.md')
    if (ROOT/'CHANGELOG.md').is_file():
        shutil.copy2(ROOT/'CHANGELOG.md',folder/'CHANGELOG.md')
    if (ROOT/'TROUBLESHOOTING.md').is_file():
        shutil.copy2(ROOT/'TROUBLESHOOTING.md',folder/'TROUBLESHOOTING.md')
    if a.platform.startswith('linux'):
        with tarfile.open(archive, 'w:gz') as tar:
            tar.add(folder, arcname=folder.name)
    else:
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
            for file in folder.rglob('*'):
                if file.is_file(): z.write(file, file.relative_to(a.dist))
print(archive)
