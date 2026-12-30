# TV Converter

Purely vibe-coded pet project I made for myself. Feel free to try it if you find it useful.

I use it to prepare films and series for my TV. It takes MKV or AVI files, keeps the video as is, and lets you choose which audio and subtitle tracks to keep. Audio can be copied or converted to AC-3, AAC or E-AC-3. Output is always MKV.

It also removes subtitle seek entries, which helped with slow seeking on my TV. Other players may behave differently.

## Download

Packages for Mac, Windows and Linux are in [Releases](https://github.com/Urnguk/tv_converter/releases/latest).

Choose a desktop download, or a filename containing `server` for the web interface. They are separate packages; you only need the one you plan to run.

Version changes are in [CHANGELOG.md](CHANGELOG.md).

For common problems and workarounds, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

- **Mac:** choose Apple Silicon (`arm64`) or Intel (`x86_64`), unzip and drag `TVConverter.app` into Applications. Requires macOS 26+.
- **Windows:** choose `x86_64` for Intel/AMD or `arm64` for Windows 11 ARM, unzip and run `TVConverter.exe`. Keep the whole folder, including `_internal`.
- **Linux:** extract and run `TVConverter/TVConverter`. Keep the whole folder. Run `./install-desktop.sh` from that folder to add it to your app menu with its icon. Built for x86_64 Linux with glibc 2.35+ (Ubuntu 22.04+).

Python and the media tools are included. macOS/Windows may warn about an unknown developer.

## Server / web interface

The separate server download opens as a normal app. Configure its port, password and network access in the app window, then use the browser interface to choose folders, tracks and audio settings for each job. Jobs continue after the browser is closed. See [SERVER.md](SERVER.md) for setup. Desktop and server packages share the same version number and GitHub release.

## Use

1. Pick a folder with MKV or AVI files. Subfolders aren't scanned.
2. Select the audio and subtitle languages you want. Older AVI files often call their audio **Unspecified**.
3. Choose the output audio format, bitrate and channels.
4. Check the files you want and click **Convert**.

Advanced Track Selection has a numbered row for each audio and subtitle track. Use **Keep** to select individual tracks and **Default** to choose which plays initially. Track numbers follow the source order, even when languages are unspecified. Selected subtitles, chapters and attachments are kept. Originals are left alone, and existing outputs aren't overwritten.

AC-3 is the default (640 kb/s, up to 5.1). AAC supports up to 8 channels; E-AC-3 supports up to 5.1 here. You can also choose stereo or copy the original audio without re-encoding it.

Video isn't converted. If the TV doesn't support the original video codec, changing the container won't fix that. Audio conversion is lossy unless you choose Copy original.

## Updates

The app checks GitHub at startup. Choose **Install and restart** to download, verify and install an update inside the app. It keeps the old version until the new one starts successfully. Finish any conversion first. From 1.3.5, Windows asks for administrator permission when the app is in a protected folder such as Program Files. After that update, close and reopen it normally.

If an update fails, the dialog shows the actual error and offers **Copy details** and **Open log folder**. Logs stay on your computer. See [TROUBLESHOOTING.md](TROUBLESHOOTING.md) for their locations and the workaround for older Windows versions.

Installing is manual if you're coming from a version older than 1.3. From 1.3 onward, use **Check for updates** inside the app.

## Run from source

You'll need Python 3.11+, FFmpeg and MKVToolNix, with `ffmpeg`, `ffprobe` and `mkvmerge` in PATH.

```sh
python -m venv .venv
# Mac/Linux:
source .venv/bin/activate
# Windows PowerShell instead:
# .venv\Scripts\Activate.ps1
python -m pip install .
python main.py
```

If something breaks, check **Details** and the logs in `.tv_converter_logs` in the output folder. You can [open an issue](https://github.com/Urnguk/tv_converter/issues); remove private paths before posting logs.
