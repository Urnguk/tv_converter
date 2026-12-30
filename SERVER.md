# Server version

One version number, separate downloads. Use the desktop package on your Mac/PC or the `tv_converter_server_…` package on the server. Keep their folders separate. The server uses a browser interface with a queue, status sidebar and details/log panel, similar to qBittorrent.

## Windows server

Extract the server ZIP into a user-owned folder, such as `C:\TVConverterServer`. In Command Prompt:

```cmd
cd /d C:\TVConverterServer
TVConverterServer.exe --host 0.0.0.0 --root "D:\Movies"
```

Replace `D:\Movies` with the actual local folder on your server. You can repeat `--root` for several drives/folders. All input and output paths must be inside these roots. No SMB round trip through your Mac is needed.

Open `http://SERVER-IP:8686` from your Mac. The console prints the password file's location (normally `%LOCALAPPDATA%\TVConverter\server\password.txt`). Read that file and enter its password in the browser. Use `--allow-host SERVER-NAME` if you prefer a hostname instead of an IP. Allow the executable through Windows Firewall on your private network if Windows asks.

The process must stay running; closing its console stops the server. To start it automatically, create a Windows Task Scheduler task for the same executable and arguments under your normal user account, triggered at startup/logon. Set the working directory to its containing folder. No administrator rights are needed for a user-owned installation and writable media folders.

## Linux / Mac server

```sh
./TVConverterServer --host 0.0.0.0 --root /srv/media
```

On Mac, state is in `~/Library/Application Support/TVConverter/server`. On Linux, state, logs and the password file default to `${XDG_STATE_HOME:-~/.local/state}/tv_converter/server`. Use a systemd user service or another process manager to keep the same command running after login. `--state /path/to/state` changes the state directory on any platform. Keep state, passwords and media outside the application folder so updates preserve them; packaged servers reject paths inside their installation folder.

## Using it

Sign in, choose **Add files**, browse a server folder and scan. Select files and individual audio/subtitle tracks, defaults, output format and a separate output folder. Language buttons apply a selection across the scan. **Add to queue** starts processing unless the queue is paused.

**Pause queue** stops the next job from starting; the current job continues. **Cancel selected** cancels queued/running jobs. Originals and existing output files stay untouched. Finished entries have a details panel and execution log. The queue persists across restarts. A job interrupted by a crash/power loss is marked **Interrupted**, not silently rerun; scan and add it again after checking its output/recovery files.

For updates, pause the queue, wait for the current conversion to finish, then choose **Check for updates**. Packaged servers download the matching server package and restart, keeping the old version until the new server confirms startup. Source checkouts update using Git. Install the server in a writable folder rather than Program Files; headless updates do not display a Windows UAC prompt.

## Network access

The default bind address is `127.0.0.1` (this computer only). `--host 0.0.0.0` enables LAN access. Password authentication, expiring sessions, origin checks and allowed media roots are enabled. Plain HTTP is intended for a trusted home LAN; do not forward this port to the Internet. Use an HTTPS reverse proxy or a private VPN for remote access. Closing your Mac/browser does not stop server-side conversions.

## Windows ARM64

The ARM64 package has native Python/Qt (or native Python for the server). The bundled FFmpeg/MKVToolNix child processes currently use x64 emulation on Windows 11 ARM. This is functional ARM support, not a claim that every bundled tool is native. The x64 desktop build remains usable under Windows emulation too; updates choose the package matching the reported architecture.

## Running from source

The server does not need Qt:

```sh
python -m pip install certifi
python server_main.py --host 0.0.0.0 --root /path/to/media
```

Install FFmpeg and MKVToolNix (`ffmpeg`, `ffprobe`, `mkvmerge` in PATH), or set `TV_CONVERTER_TOOLS` to their folder. Server packages include the tools and Python.
