# Server version

Run TV Converter Server as an app and control conversions from a browser.

## Start

1. Download the **`tv_converter_server_…`** package for the server computer from [Releases](https://github.com/Urnguk/tv_converter/releases/latest) and extract it.
2. Open **TVConverterServer.exe** on Windows, **TVConverterServer.app** on macOS, or **TVConverterServer** on Linux. Keep the whole extracted folder. On macOS, the app can also be dragged into Applications.
3. In the app window, choose a **port** (default `8686`), set or copy the **password**, and enable network access if other devices will connect. Click **Start server**.
4. Click **Open web interface** on the same computer, or **Copy network address** and open that address on another device. Sign in with the password from the app.

Settings are saved. **Start the server when this app opens** and **Open this app at login** are optional. If Windows asks about firewall access, allow it on the private network.

## Convert

In the browser, click **Add files**. Choose input and output folders **for that job**, scan, select files, languages/tracks and audio settings, then add them to the queue. The folder browser shows locations accessible to the account running the server.

All processing and files stay on the server. Closing the browser does not stop conversions. Closing the app window keeps a running server in the tray/menu bar when available; **Quit** stops it.

## Jobs

Click any job to inspect its details or execution log. Select queued jobs to **Move up/down**, **Run next**, or **Edit job**. Pause the queue before editing if it might start immediately.

**Switch now** stops the current conversion and starts the chosen job. The stopped conversion goes back into the queue and restarts from the beginning when its turn returns. If completed work needs recovery, the job is marked Interrupted with the recovery path instead.

**Pause queue** lets the current job finish and holds the next one. **Cancel selected** cancels the selected jobs.

## Updates

Pause the queue, wait for the current job to finish, then choose **Check for updates** in the browser. The server installs its own package and restarts. Keep the application in a writable location.

Use the web interface on a trusted network. For remote access, use a VPN; do not expose its port directly to the Internet.

<details>
<summary>Optional headless mode</summary>

For computers without a graphical desktop:

```sh
TVConverterServer --headless --host 0.0.0.0 --port 8686
```

The console prints the password file's location. Optional `--root` arguments restrict which folders are accessible. `--state /path/to/settings` changes where settings, logs and the queue are stored. Keep media and settings outside the application folder.

Windows ARM64 requires Windows 11 ARM; bundled media tools use x64 emulation.

</details>
