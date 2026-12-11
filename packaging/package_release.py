"""Package native builds with sources and record checksums for GitHub Releases."""
import argparse
import hashlib
import tarfile
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tv_converter import __version__

p = argparse.ArgumentParser()
p.add_argument('--dist', type=Path, required=True)
p.add_argument('--output', type=Path, default=ROOT/'release-assets')
p.add_argument('--platform', choices=['macos-arm64','macos-x86_64','windows-x86_64','linux-x86_64'], required=True)
a = p.parse_args()
a.output.mkdir(parents=True, exist_ok=True)
name = f'tv_converter_{__version__}'
extension = '.tar.gz' if a.platform.startswith('linux') else '.zip'
archive = a.output/f'{name}_{a.platform}{extension}'
if a.platform.startswith('macos'):
    subprocess.run(['ditto','-c','-k','--sequesterRsrc','--keepParent',
                    str(a.dist/(name+'.app')),str(archive)], check=True)
else:
    folder = a.dist/name
    shutil.copy2(ROOT/'README.md',folder/'README.md')
    shutil.copy2(ROOT/'THIRD_PARTY.md',folder/'THIRD_PARTY.md')
    with zipfile.ZipFile(folder/'Development-source.zip','w',zipfile.ZIP_DEFLATED) as z:
        for file in ROOT.rglob('*'):
            if file.is_file() and not any(x in ('.git','__pycache__','vendor','release-assets','build','dist','.build-venv') for x in file.relative_to(ROOT).parts):
                z.write(file,file.relative_to(ROOT))
    if a.platform.startswith('linux'):
        with tarfile.open(archive, 'w:gz') as tar:
            tar.add(folder, arcname=folder.name)
    else:
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
            for file in folder.rglob('*'):
                if file.is_file(): z.write(file, file.relative_to(a.dist))
with archive.open('rb') as f:
    digest = hashlib.file_digest(f,'sha256').hexdigest()
archive.with_name(archive.name + '.sha256').write_text(f'{digest}  {archive.name}\n')
print(archive)
