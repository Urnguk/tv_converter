"""Check icons in the native release, including the Linux app-menu entry."""
import argparse
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

p=argparse.ArgumentParser();p.add_argument('--dist',type=Path,required=True);p.add_argument('--server',action='store_true');a=p.parse_args()
name='TVConverterServer' if a.server else 'TVConverter'
root=a.dist.resolve()/name
if os.name=='nt':
    import pefile  # installed by PyInstaller on Windows
    pe=pefile.PE(str(root/(name+'.exe')))
    resources={entry.id:entry for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries}
    assert 14 in resources, 'Executable has no icon group'
    icons=[]
    for entry in resources[3].directory.entries:
        for language in entry.directory.entries:
            data=language.data.struct
            icons.append(pe.get_data(data.OffsetToData,data.Size))
    ico=(root/'tv_converter.ico').read_bytes()
    count=struct.unpack_from('<H',ico,4)[0]
    for n in range(count):
        width,height,_,_,_,_,size,offset=struct.unpack_from('<BBBBHHII',ico,6+16*n)
        assert ico[offset:offset+size] in icons, f'Missing icon size {width or 256}'
    pe.close()
    print('Windows executable contains every icon size, including 256px.')
elif sys.platform.startswith('linux'):
    with tempfile.TemporaryDirectory(prefix='TV Converter Проба ') as temp:
        env=dict(os.environ,XDG_DATA_HOME=temp)
        subprocess.run([str(root/'install-desktop.sh')],env=env,check=True)
        desktop=Path(temp)/('applications/local.tvconverter.server.desktop' if a.server else 'applications/local.tvconverter.desktop')
        assert desktop.is_file(), 'App-menu shortcut was not created'
        text=desktop.read_text()
        assert str(root/'tv_converter.png') in text
        assert str(root/name) in text
        subprocess.run(['desktop-file-validate',str(desktop)],check=True)
    print('Linux packaged launcher and desktop entry passed.')
else:
    import plistlib
    bundle=a.dist.resolve()/(name+'.app')
    info=plistlib.loads((bundle/'Contents/Info.plist').read_bytes())
    assert (bundle/'Contents/Resources'/info['CFBundleIconFile']).is_file()
    print('Mac app icon is present.')
