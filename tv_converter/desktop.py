"""Install a Linux app-menu entry for the extracted portable package."""
import os
from pathlib import Path
import sys

DESKTOP_ID = 'local.tvconverter'


def escape_value(text):
    return str(text).replace('\\', '\\\\').replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')


def quote_exec(path):
    text = str(path).replace('%', '%%')
    for char in ('\\', '"', '`', '$'):
        text = text.replace(char, '\\'+char)
    return escape_value('"'+text+'"')


def install_shortcut(root=None,server=False):
    root = Path(root or Path(sys.executable).parent).resolve()
    executable, icon = root/('TVConverterServer' if server else 'TVConverter'), root/'tv_converter.png'
    if not executable.is_file() or not icon.is_file():
        raise RuntimeError('Keep TVConverter and tv_converter.png together in the extracted app folder.')
    data = Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')
    if not data.is_absolute():
        data = Path.home()/'.local/share'
    folder = data/'applications';folder.mkdir(parents=True, exist_ok=True)
    target = folder/(DESKTOP_ID+('.server' if server else '')+'.desktop')
    target.write_text('\n'.join([
        '[Desktop Entry]', 'Type=Application', 'Name=TV Converter'+(' Server' if server else ''),
        'Comment=Prepare MKV and AVI files for a TV',
        'Exec='+quote_exec(executable), 'Icon='+escape_value(icon),
        'Terminal=false', 'Categories=AudioVideo;Video;',
        'StartupNotify=true', '',
    ]), encoding='utf-8')
    return target
