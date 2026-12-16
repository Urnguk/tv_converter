# Later: 1.3.5

Bundle these changes into 1.3.5 once enough have accumulated.

- Windows: prompt for admin rights when updating from a protected folder such as Program Files. Updates in user-owned folders should stay permission-free.
- All platforms: save update diagnostics in `logs/updates` inside the app/script folder, including the actual failure reason, and make them accessible from the error dialog.
- Investigate the reported Windows update rollback after an admin launch.
