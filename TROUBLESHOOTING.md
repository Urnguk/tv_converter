# Common problems

## Windows update fails in Program Files

You may see **Access denied / WinError 5**, or **Update not installed** with **WinError 32** in the update log. The updater needs permission to write to the install folder, and Windows may also keep that folder locked.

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
