"""Build on the target OS. All media tools are private in packaged apps."""
from pathlib import Path
import argparse
import os
import plistlib
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tv_converter import __version__
parser=argparse.ArgumentParser()
parser.add_argument('--server', action='store_true', help='Build the server application with GUI and optional headless mode')
parser.add_argument('--macos-min-version',default='26.0',help='Minimum macOS supported by the bundled media tools')
parser.add_argument('--tools',type=Path,help='Directory containing private ffmpeg, ffprobe, mkvmerge and dependencies')
parser.add_argument('--ffmpeg',type=Path)
parser.add_argument('--ffprobe',type=Path)
parser.add_argument('--mkvmerge',type=Path)
parser.add_argument('--dist',type=Path,default=ROOT.parent/'releases')
parser.add_argument('--work',type=Path,default=ROOT/'build')
a=parser.parse_args()
NAME='TVConverterServer' if a.server else 'TVConverter'
a.work.mkdir(parents=True,exist_ok=True)
args=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--windowed','--name',NAME,
      '--distpath',str(a.dist.resolve()),'--workpath',str(a.work.resolve()/'cache'),
      '--specpath',str(a.work.resolve()),'--paths',str(ROOT),
      '--osx-bundle-identifier','local.tvconverter.server' if a.server else 'local.tvconverter.desktop']
if os.name=='nt':
    version_resource=ROOT/'packaging'/'version_windows.txt'
    if a.server:
        server_version=a.work.resolve()/'version_windows_server.txt'
        server_version.write_text(version_resource.read_text().replace('TV Converter','TV Converter Server').replace('TVConverter.exe','TVConverterServer.exe').replace('tv_converter_','tv_converter_server_'))
        version_resource=server_version
    args+=['--version-file',str(version_resource)]
if sys.platform=='darwin':
    args+=['--target-architecture','arm64' if os.uname().machine=='arm64' else 'x86_64']
if a.server:
    args+=['--add-data',str(ROOT/'tv_converter/web')+os.pathsep+'tv_converter/web']
icon=ROOT/'packaging'/'tv_converter.icns'
if sys.platform=='darwin' and icon.exists():args+=['--icon',str(icon)]
if os.name=='nt':args+=['--icon',str(ROOT/'packaging/tv_converter.ico')]
args+=['--add-data',str(ROOT/'packaging/tv_converter.png')+os.pathsep+'assets']
suffix='.exe' if os.name=='nt' else ''
if a.tools:
    folder=a.tools.resolve()
    for name in ('ffmpeg','ffprobe','mkvmerge'):
        if not (folder/(name+suffix)).is_file():raise SystemExit(f'Missing {name+suffix} in {folder}')
    for file in folder.rglob('*'):
        if file.is_file():
            dest=Path('vendor')/file.relative_to(folder).parent
            kind='--add-binary' if file.suffix.lower() in ('.exe','.dll','.dylib') or file.name in ('ffmpeg','ffprobe','mkvmerge') else '--add-data'
            args += [kind,str(file.resolve())+os.pathsep+str(dest)]
else:
    if os.name=='nt':raise SystemExit('Windows builds require --tools with the full private tool folder.')
    for name in ('ffmpeg','ffprobe','mkvmerge'):
        file=getattr(a,name)
        if not file or not file.is_file():raise SystemExit(f'Provide --{name} with its executable path.')
        args += ['--add-binary',str(file.resolve())+os.pathsep+'vendor']
# Record the actual versions in this build, not assumptions from another OS.
import importlib.metadata
version_info = [f'TV Converter {__version__}', f'Python {sys.version}',
                f'PySide6-Essentials {importlib.metadata.version("PySide6-Essentials")}']
for name in ('ffmpeg','ffprobe','mkvmerge'):
    tool = a.tools.resolve()/(name+suffix) if a.tools else getattr(a,name).resolve()
    result = subprocess.run([str(tool), '--version' if name=='mkvmerge' else '-version'],
                            capture_output=True,text=True,encoding='utf-8',errors='replace',check=True)
    version_info.append(result.stdout)
version_file = a.work.resolve()/'BUILD_INFO.txt'
version_file.write_text('\n'.join(version_info),encoding='utf-8')
args += ['--add-data',str(version_file)+os.pathsep+'.']
args += [str(ROOT/('server_main.py' if a.server else 'main.py'))]
os.environ.setdefault('PYINSTALLER_CONFIG_DIR',str(a.work.resolve()/'pyinstaller-config'))
subprocess.run(args,cwd=ROOT,check=True)
if sys.platform!='darwin':
    folder=a.dist.resolve()/NAME
    shutil.copy2(ROOT/'packaging/tv_converter.png',folder/'tv_converter.png')
    if os.name=='nt':
        shutil.copy2(ROOT/'packaging/tv_converter.ico',folder/'tv_converter.ico')
    else:
        launcher=folder/'install-desktop.sh'
        shutil.copy2(ROOT/'packaging/install-desktop.sh',launcher)
        if a.server:launcher.write_text(launcher.read_text().replace('"$app_dir/TVConverter"','"$app_dir/TVConverterServer"'))
        launcher.chmod(0o755)
if sys.platform=='darwin':
    bundle=a.dist.resolve()/f'{NAME}.app'
    info=bundle/'Contents'/'Info.plist'
    metadata=plistlib.loads(info.read_bytes())
    metadata.update(CFBundleShortVersionString=__version__,CFBundleVersion=__version__,
                    CFBundleDisplayName=f'TV Converter {"Server " if a.server else ""}{__version__}',
                    LSMinimumSystemVersion=a.macos_min_version)
    info.write_bytes(plistlib.dumps(metadata))
    subprocess.run(['codesign','--force','--deep','--sign','-',str(bundle)],check=True)
    subprocess.run(['codesign','--verify','--deep','--strict',str(bundle)],check=True)
print('Built in',a.dist.resolve())
