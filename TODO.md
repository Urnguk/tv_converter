# 1.3.6

Implemented:

- Server web interface with persistent queue, track selection, progress/logs and updates.
- Windows ARM64 application/server packages; bundled media tools run under x64 emulation.
- Reworked desktop worker cleanup and added repeated startup/update/job cleanup tests.
- Restored Windows installation ACLs after updates, including upgrades from 1.3.5.
- Safe no-overwrite rename/copy final saves without hard links; preflight output support and preserve completed work after save failures.

Validation:

- Native builds, conversions, applicable access checks and updater tests passed for Windows x64/ARM64, Mac ARM64/Intel and Linux x64 in [CI](https://github.com/Urnguk/tv_converter/actions/runs/52810513892).

Follow-up checks:

- Verify the final-save change on the actual SMB share; local no-overwrite/recovery tests cover the implementation, but SMB server capabilities vary.
- The exact cause of the original Mac crash remains unconfirmed; the new worker lifecycle removes the competing Qt deletions seen in the report.
