# Common problems

## Windows update fails in Program Files

You may see **Access denied / WinError 5**, or **Update not installed** with **WinError 32** in the update log. The updater needs permission to write to the install folder, and Windows may also keep that folder locked.

Updates started by 1.3.5 or newer request administrator permission when needed and avoid locking the install folder. When updating an older version to 1.3.5, you may still need this workaround once.

This workaround was confirmed when updating from 1.3.3 to 1.3.4:

1. Close TV Converter completely, including any other open copies.
2. Search Start for **cmd**, choose **Run as administrator**, and accept the Windows prompt.
3. Enter this command and press **Enter**:

   ```cmd
   cd /d C:\
   ```

4. Then enter this as a **separate command** and press **Enter**:

   ```cmd
   "C:\Program Files\TVConverter\TVConverter.exe"
   ```

   Adjust the path if you installed it somewhere else.

5. In the app, choose **Check for updates → Install and restart**.

After updating, you can close the app and launch it normally.

If it still fails, open `plan.json` in the newest `C:\Program Files\.TVConverter-update-…` folder with Notepad. Select **All files (*.*)** in the Open dialog to see it. The `error` field contains the actual failure reason; include it when [opening an issue](https://github.com/Urnguk/tv_converter/issues).

If the update finishes but the app folder or shortcut says **Access denied**, open **Command Prompt → Run as administrator** again and run:

```cmd
icacls "C:\Program Files\TVConverter" /reset /T /C
```

Adjust the path if needed, then open the app normally. This restored folder and shortcut access in the reported case. The earlier admin workaround may have contributed to the restricted permissions; the exact cause is still unconfirmed.

## Update logs

From 1.3.5, use **Copy details** or **Open log folder** in the update error dialog.

- **Windows:** `logs/updates` inside the app folder. If it is not writable, `%LOCALAPPDATA%/TVConverter/logs/updates`.
- **Mac:** `~/Library/Logs/TVConverter/updates`.
- **Linux:** `${XDG_STATE_HOME:-~/.local/state}/tv_converter/logs/updates`.

Reports contain the failing step, error and any captured startup output. Remove private paths before sharing them.

## Shortcut has no icon

On Windows, make a new shortcut to `TVConverter.exe` from the 1.3.5 package. For an existing shortcut, open **Properties → Change Icon** and select `tv_converter.ico` in the app folder.

On Linux, run `./install-desktop.sh` in the extracted folder. This adds an app-menu entry with the icon; keep the folder where it is, or run the script again after moving it. The executable itself may still show a generic file-manager icon.

## SMB output fails at the final step

In 1.3.5, publication used a hard link, which some SMB shares reject with **Operation not supported / Errno 45**. That version can remove the temporary converted file after the error, even though conversion itself finished.

1.3.6 uses a no-overwrite rename when supported, or an exclusive-create copy when the filesystem rejects it, and checks output support before converting. On the copy fallback, the final filename is visible while copying: wait for **Complete** before using it. A failed/cancelled copy can leave a partial destination that needs manual inspection; the verified source is preserved. A completed file is preserved with a recovery path if final publication later fails (for example, if the connection drops). If the share rejects exclusive creation/copy too, use a local output folder and copy the result back, or run the server version directly on the storage machine. To recover completed work, open the recovery folder shown in the error and copy/rename `ready.mkv` after restoring the connection.

## Server cannot see a folder

Use folders accessible to the account running the server. Optional `--root` restrictions apply only when configured in headless mode. A Windows task/service may not see drive letters mapped in another login session; use an accessible local path or UNC share and an account with permission. See [SERVER.md](SERVER.md).
