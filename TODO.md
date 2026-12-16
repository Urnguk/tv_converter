# Later: 1.3.5

Bundle these changes into 1.3.5 once enough have accumulated.

- Windows: prompt for admin rights when updating from a protected folder such as Program Files. Updates in user-owned folders should stay permission-free.
- All platforms: save update diagnostics with the actual failure reason and make them accessible from the error dialog. On macOS, use `~/Library/Logs/TVConverter/updates`; on Linux, use `${XDG_STATE_HOME:-~/.local/state}/tv_converter/logs/updates`; on Windows, use `logs/updates` inside the app/script folder.
- Investigate the reported Windows update rollback after an admin launch.
