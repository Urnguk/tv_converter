"""Keep Homebrew's media-tool Qt separate from the GUI's PySide Qt."""
from pathlib import Path
import shutil
import subprocess
import sys


def isolate(folder):
    folder = Path(folder)
    for name in ('ffmpeg', 'ffprobe', 'mkvmerge'):
        tool = folder / name
        dependencies = subprocess.check_output(['otool', '-L', str(tool)], text=True)
        for line in dependencies.splitlines()[1:]:
            dependency = line.strip().split(' (', 1)[0]
            if not dependency.startswith('/') or '.framework/' not in dependency:
                continue
            source = Path(dependency)
            framework = next((p for p in source.parts if p.startswith('Qt') and p.endswith('.framework')), None)
            if framework is None:
                continue
            private_name = 'libTVConverterMedia' + framework.removesuffix('.framework') + '.dylib'
            private = folder / private_name
            if not private.exists():
                shutil.copy2(source.resolve(), private)
                private.chmod(0o755)
                subprocess.run(['install_name_tool', '-id', '@rpath/' + private_name, str(private)], check=True)
                subprocess.run(['codesign', '--force', '--sign', '-', str(private)], check=True)
            tool.chmod(0o755)
            subprocess.run(['install_name_tool', '-change', dependency,
                            '@loader_path/' + private_name, str(tool)], check=True)
        subprocess.run(['codesign', '--force', '--sign', '-', str(tool)], check=True)


if __name__ == '__main__':
    isolate(sys.argv[1])
