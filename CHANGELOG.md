# Changes

## 1.3.2 — 12 December 2026

- Fixed a Mac crash when scanning files: scan and conversion results now update the interface on its main thread.
- Kept the track selection fixes from 1.3.1.
- Removed duplicate checkbox indicators and clipped labels on Mac.

## 1.3.1 — 12 December 2026

Mac users should use 1.3.2, which also fixes a scan crash found during native testing.

- Visible Keep and Default checkboxes for individual tracks.
- Audio and subtitle tracks are numbered, so you can tell them apart when their language is unspecified.
- Clicking a track name also selects or deselects it.
- Fixed the stale selection warning after choosing an audio track.
- Published update packages are kept unchanged, avoiding verification failures during an update.

## 1.3 — 11 December 2026

- AVI input alongside MKV. Output is always MKV; video is copied without re-encoding.
- Choose AC-3, AAC, E-AC-3 or copy the original audio, with bitrate and channel controls.
- In-app updates from GitHub: download, verify, install and restart, with rollback if startup fails.
- Downloads for Apple Silicon Mac, Intel Mac, Windows and Linux.
- Audio conversion uses a separate intermediate file before remuxing with the original video and selected subtitles.
