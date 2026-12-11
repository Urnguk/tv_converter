# TV Converter 1.3

A small desktop utility for preparing **MKV and AVI files for a TV**. Video is copied without re-encoding; you choose which audio and subtitle tracks to keep and what to do with the audio. The result is always an **MKV** file.

[Download the latest release](https://github.com/Urnguk/tv_converter/releases/latest) · [Report a problem](https://github.com/Urnguk/tv_converter/issues)

## Download and install

Open the latest release and choose the ZIP for your computer:

| Download ending | Computer |
| --- | --- |
| `macos-arm64.zip` | Mac with an Apple Silicon chip (M1, M2, M3, etc.) |
| `macos-x86_64.zip` | Intel Mac |
| `windows-x86_64.zip` | Windows PC with an Intel or AMD 64-bit processor |
| `linux-x86_64.tar.gz` | Linux PC with an Intel or AMD 64-bit processor |

**Mac:** Unzip the download, then drag `tv_converter_1.3.app` into **Applications**. Open it from there. To see which chip your Mac has, open **Apple menu → About This Mac**. GitHub-built Mac releases target macOS 15 or later; locally built copies can have a higher minimum depending on their bundled tools.

**Windows:** Unzip the download into a folder of your choice and open `tv_converter_1.3.exe` inside it. Keep the **entire extracted folder**, including `_internal`—the EXE is not a standalone file. You can make a shortcut to the EXE. The build targets 64-bit Windows 10/11; it is not a Windows ARM native build.

**Linux:** Extract the tarball and run `tv_converter_1.3/tv_converter_1.3`. Keep the entire folder, including `_internal`. Builds target a desktop Linux distribution with glibc 2.35 or later (Ubuntu 22.04+). ARM Linux is not included. Some minimal installations need Qt's system graphics libraries:

```sh
sudo apt install libegl1 libopengl0 libxcb-cursor0 libxkbcommon-x11-0
```

Python, Qt and the media-processing tools are included in packaged downloads. You do not need to install them separately.

This is a personal project without paid publisher certificates or Apple notarization. Your operating system may warn about an unrecognized developer or prevent a downloaded build from opening. Only run builds you trust; this project does not ask you to disable system-wide security protections.

## Convert files

1. Choose an **input folder** containing `.mkv` or `.avi` files. Files directly in the folder are scanned; subfolders are not.
2. Choose the **Save to** folder. By default, the app creates a sibling folder ending in `_converted`.
3. Choose the audio and subtitle **languages** to keep. English starts selected when present. Older AVI files often have no language information; select **Unspecified** for those tracks, or use Advanced Track Selection.
4. Choose **Output audio**, bitrate and channel handling.
5. Leave the desired files checked and click **Convert**. Any downmix warning is shown before conversion starts.
6. Copy the completed MKVs to your TV drive.

Original files are not changed. Existing output files are never overwritten. Cancellation removes the unfinished conversion and keeps earlier completed files.

### Audio options

| Format | Behaviour |
| --- | --- |
| **AC-3** | Default: 640 kb/s. Commonly supported for TV surround sound. Up to 5.1 channels. |
| **AAC** | A compressed alternative, defaulting to 384 kb/s. Preserves up to 8 channels where supported by the encoder. Check your TV's multichannel AAC support. |
| **E-AC-3** | Dolby Digital Plus, defaulting to 640 kb/s. This build supports up to 5.1 channels. Requires support from your TV/player. |
| **Copy original audio** | Copies selected audio without re-encoding. No audio quality loss, but your TV must support the original codec. Bitrate/channel controls are disabled. |

**Preserve channels where supported** retains the original channel count up to the selected encoder's limit. Tracks above that limit are downmixed after a warning. **Stereo** requests two channels; **Up to 5.1** limits larger layouts to six channels without expanding mono or stereo.

Converting audio is lossy for AC-3, AAC and E-AC-3. Video remains unchanged for every option. Changing AVI to MKV does **not** make an unsupported video codec compatible with your TV. The app does not currently convert video codecs, HDR formats or bitmap subtitles.

### Track selection and subtitles

Simple mode keeps every track in the languages you select. One selected subtitle becomes the default, with English SDH preferred over regular English or forced-only subtitles. **Advanced Track Selection** lets you choose individual tracks, their defaults, and per-file exceptions.

Selected subtitles, chapters and attachments such as fonts and cover art are retained where supported by the input container. Video seek entries are kept; subtitle seek entries are omitted because this improved seeking on the TV used to test the original app. Subtitles may take a short time to appear after seeking. Behaviour can differ on other TVs.

### Output filenames

`film.avi` becomes `film.mkv`; an MKV normally keeps its filename. If the selected batch contains both `film.avi` and `film.mkv`, they become `film.avi.mkv` and `film.mkv.mkv` so they cannot overwrite one another. Any remaining naming collision is reported before conversion.

## Updates

The app checks GitHub for a newer stable release shortly after launch. A failed background check is ignored so an offline connection does not prevent conversion. You can also use **Check for updates**.

When a newer version is available, the app offers the download for your OS and architecture. Unrecognized platforms open the release page instead. Download the package in your browser, close the old app and replace it with the new one.

**Installation is manual:** the app does not download, run or replace executables in the background. Update checks use the public GitHub release API; your media files and paths are not uploaded. The same source and version are used on Mac, Windows and Linux, with separate native packages.

## Troubleshooting

- **No audio selected:** select an audio language that is actually present. AVI tracks often appear as Unspecified.
- **The TV still cannot play the video:** the original video codec is copied. A separate video conversion may be needed.
- **No sound on the TV:** try AC-3 or stereo. Copying an unsupported codec into MKV will not fix playback.
- **Output already exists:** choose a different output folder or move the previous output first.
- **Not enough space:** the original remains in place while a finished MKV and temporary audio file are created. Use a disk with enough free space.
- **Conversion failed:** use **Details**. Logs are also saved in `.tv_converter_logs` in the output folder. Do not send private file paths or metadata publicly unless you are comfortable sharing them.
- **Publishing failed on an external drive:** convert to a local filesystem first, then copy the finished files to the drive. The no-overwrite publication step requires hard-link support.

## Run from source

Use Python 3.11 or later and install FFmpeg, ffprobe and MKVToolNix for your OS. Then, from the repository folder:

```sh
python -m venv .venv
```

Activate it with `source .venv/bin/activate` on Mac/Linux, or `.venv\Scripts\Activate.ps1` in Windows PowerShell, then:

```sh
python -m pip install .
python main.py
```

The development app finds media tools in `PATH`. Alternatively set `TV_CONVERTER_TOOLS` to a folder containing `ffmpeg`, `ffprobe` and `mkvmerge` (with `.exe` on Windows). Packaged apps use their bundled tools.

Run the unit tests with:

```sh
python -m unittest discover -s tests -v
```

Set `TV_CONVERTER_TOOLS` to enable integration tests as well. These create real AVI/MKV samples, convert them through all audio modes and check lossless copying, track metadata, chapters, attachments and seek entries.

## Builds and releases

GitHub Actions tests and builds on pushes to `main` and on pull requests. It builds Apple Silicon Mac, Intel Mac, Windows x64 and Linux x64 packages and tests their bundled tools and GUI initialization.

To publish a version:

1. Change `tv_converter/__init__.py`, the version in `pyproject.toml` and the Windows version resource in `packaging/version_windows.txt`.
2. Update this README and `RELEASE_NOTES.md`.
3. Commit and push the changes, then push a matching tag—for this version, `v1.3`.

```sh
git tag v1.3
git push origin main v1.3
```

The workflow refuses a tag that differs from the app's version. Only after every build passes does it create the GitHub release and attach ZIP downloads and SHA-256 checksums. No paid signing credentials are required. The source remains available on GitHub and is also included in packaged distributions.

For local builds, install `requirements-build.txt`, then use `packaging/build.py --help`. Windows tool staging is provided in `packaging/stage_windows_tools.ps1`. Builds must run on their target operating system.

## Third-party components

Media processing uses FFmpeg/ffprobe and MKVToolNix, with Python and PySide6/Qt for the interface. See [THIRD_PARTY.md](THIRD_PARTY.md) and the bundled license materials for their licenses, source links and build details. No project-wide license for TV Converter's own code has been selected yet.
