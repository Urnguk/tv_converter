# Third-party components

TV Converter uses separate command-line media tools and dynamically linked Qt libraries. These components retain their own licenses; inclusion does not change those licenses.

| Component | License information | Source / project |
| --- | --- | --- |
| FFmpeg and ffprobe | LGPL or GPL depending on the exact build. Inspect `ffmpeg -version` for its configuration and `ffmpeg -L` for its license. | https://ffmpeg.org/ · https://ffmpeg.org/releases/ · https://ffmpeg.org/legal.html |
| MKVToolNix / mkvmerge | GPL v2 or later; retain the distribution's notices and matching source/build materials. | https://mkvtoolnix.download/ · https://mkvtoolnix.download/sources/ |
| PySide6 Essentials, Shiboken6 and Qt | LGPL/GPL/commercial options, with module-specific terms. Qt remains dynamically linked. | https://doc.qt.io/qtforpython-6/licenses.html · https://code.qt.io/ |
| PyInstaller | GPL with a bootloader exception for packaged applications. | https://pyinstaller.org/ · https://github.com/pyinstaller/pyinstaller |
| certifi | Mozilla Public License 2.0; CA certificates for verified HTTPS update checks. | https://github.com/certifi/python-certifi |
| Python | Python Software Foundation license and included notices. | https://www.python.org/psf/license/ · https://www.python.org/downloads/source/ |

`BUILD_INFO.txt` in the packaged runtime records the Python/Qt and media-tool versions actually included. `Development-source.zip` contains TV Converter's own source and build instructions. It is not the source archive for all third-party dependencies.

The local Mac build uses the private tools from version 1.2.3: FFmpeg/ffprobe 9.0.1 and MKVToolNix 102.0. GitHub builds obtain native media tools from Homebrew on macOS, Chocolatey on Windows, and Ubuntu packages on Linux; their versions may differ. The Windows staging script retains the accompanying FFmpeg and MKVToolNix documentation/license files. The Mac workflow retains available package documentation and Homebrew formula metadata.

For redistribution, keep applicable notices and license texts with the binaries and provide the corresponding source/build materials required by their licenses for those exact builds. The upstream links above identify the projects and source releases; they are not a claim that TV Converter's own source archive contains every bundled dependency.
