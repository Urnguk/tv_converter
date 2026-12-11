# Version 1.3 validation

Checked locally on Apple Silicon macOS:

- 53 tests pass: 40 core unit tests, seven updater tests, four Qt worker tests and two integration tests containing all four audio formats for both AVI and MKV, and compressed-stream hash checks.
- AVI fixtures include MPEG-4 video with B-frames and MP3 audio. MKV fixtures include subtitles, chapters and a font attachment.
- Copy original audio retains identical compressed audio and video SHA-256 hashes for the tested AVI-to-MKV conversion.
- Audio profile tests cover codec/bitrate validation, stereo selection, encoder channel limits, copy-mode restrictions and downmix warnings.
- Output naming tests cover mixed AVI/MKV collisions and secondary collisions.
- Update tests cover numeric versions, all platform downloads, missing assets, invalid/external URLs, verified TLS, offline behaviour and GUI-thread delivery.
- Native Mac app builds successfully with PyInstaller. Bundled tools and GUI initialization pass their self-tests; the ad-hoc code signature verifies.
- The native interface displays the new audio controls and scans an AVI sample.

Windows, Intel Mac and Linux builds are defined in GitHub Actions but have not yet been executed for this release. The workflow tests each native build before publishing it. Local app binaries are not Apple-notarized or signed with a paid publisher certificate.

The 1.2.3 engine was previously tested on the full 49 GB Final Fantasy: The Spirits Within source. Version 1.3 uses the same audio-only intermediate approach; this release has been tested with synthetic fixtures rather than reconverting that entire film.

The first Windows CI run exposed Unix-only mkvmerge charset arguments. The command builder now omits those flags on Windows while retaining UTF-8 handling on Mac/Linux. A regression test covers Windows identification commands.
