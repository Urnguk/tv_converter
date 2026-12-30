# Planned for 1.3.6

- Windows: investigate restricted app-folder permissions after the admin update workaround (exact cause unconfirmed). The documented permission reset restored folder and shortcut access. Check staging-folder ACLs and verify normal-user access after updates.
- Windows ARM64: add a native package with bundled media tools and matching automatic updates; test the current x64 package under emulation too.
- Investigate the intermittent startup crash seen on Mac 1.3.5: suspected Qt worker/thread cleanup after the automatic update check. Check Windows and Linux too; the code is shared, but the exact cause and cross-platform impact are unconfirmed.

# Later

- Web interface/server mode: select server-side files and conversion options, run conversions entirely on the server, and manage the queue, progress and logs from a browser without keeping the Mac app open.
