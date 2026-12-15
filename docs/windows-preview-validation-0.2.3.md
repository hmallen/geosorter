# GeoSorter 0.2.3 local validation

> **Historical test build.** The hashes and FFmpeg blocker below describe the
> earlier Gyan-based rehearsal. The [replacement build and redistribution
> review](ffmpeg-redistribution.md) supersede it. Clean Windows acceptance
> remains pending.

**December 15, 2026 · Distribution remains on hold.** This record covers an
unsigned test build from a modified checkout based on
[0.2.2](https://github.com/hmallen/geosorter/commit/a081c930a16f0898f5b357d5c86658baefe3077b).
The checks used disposable catalogs, synthetic recordings and repository
fixtures. No personal library was migrated. No release was published.

## What changed

The [review](reviews/2026-12-15/README.md) identified four ways to lose media
and four catalog or recovery failures. Testing uncovered another deletion risk
in Repair and a Windows shutdown hang. The
[media regression tests](../tests/test_media_integrity.py) now run in the main suite.

| Operation | Observed result after the fix |
| --- | --- |
| Import | A 10-byte append during sidecar copying preserved the new content. Retry warned about the earlier copy, used a new shared suffix and passed verification for both files. Undo restored the completed pair byte for byte. |
| Retry and collisions | Between C: and X:, an interruption left a verified MP4 and an unfinished SRT. Retry recreated a missing MP4 from the source. A conflicting replacement stopped the retry with exit code 1 and preserved both versions. Automated checks also cover files appearing during copy or rename. |
| Restart and reused paths | A moved SRT retained its link and GPS track through restart. A new recording at a previously imported card path appeared in preview and imported as a separate capture. |
| Undo and Rescan | An edited library copy caused a conflict and kept both files. Simulated drive loss, remapping, permission failures and concurrent catalog edits blocked stale pruning. Confirmed missing files remained removable from the index. |
| Accepted repairs | Verification and location assignment recognized the replacement. Undo returned the repaired video to the inbox. The original remained in `_repair/backups/`. Interrupted swaps required proof of both files. |
| Repair scan and deletion | With `ffprobe` absent, Chrome showed no Delete action for either test video. With it restored, only the malformed 21-byte file was eligible. Deleting it left the 8,448-byte playable MP4 and its catalog row intact. |

**Before upgrading**, back up the catalog, configuration and original media.
The desktop makes a separate backup before migrating schema 7 to 8. Make a
backup manually before using the CLI. Wait for uploads to finish. POSIX locks
are advisory and network filesystems vary. [Recovery instructions](../README.md#recovering-an-interrupted-import)
cover retries and conflicts. Follow the [rollback guidance](windows-preview-release.md#media-protection-in-the-023-source-candidate)
if returning to 0.2.2.

## Checks run locally

| Environment | Result |
| --- | --- |
| Windows 11 x64 build 22631, Python 3.13.11, FFmpeg 9.0.1, ExifTool 13.59 | 807 passed, 5 skipped |
| Windows 11 x64, Python 3.14.2, FFmpeg 8.0.1, ExifTool 13.38 | 807 passed, 5 skipped |
| Ubuntu under WSL, Python 3.13.12, FFmpeg 4.4.2, ExifTool 13.59 | 805 passed, 7 skipped |
| Focused media tests on Windows | 55 passed, 1 POSIX-only skip, included in the suite above |
| Node 24.12.0, clean npm install from the lockfile | 364 passed in 34 files. ESLint, TypeScript and Vite production build passed. |
| Source checks | Ruff 0.12.0, `uv lock --check` and `git diff --check` passed. |

Skips cover platform-specific checks, missing private DJI fixtures and panorama
tiles or Hugin. Physical NAS disconnection and a live untrunc recovery remain
untested. Repair acceptance used a staged playable replacement.

### Chrome and the Windows app

- With the CARTO map blocked, both manual and desktop modes listed all four
  test captures. The manual server kept three videos when Photos was disabled.
  Retrying the map restored viewport filtering and retained the selection.
- At 390 × 844, a saved marker opened the second recording paused at 2.375 s.
  Fullscreen retained that time. CPU-only HEVC playback used an H.264 proxy.
- Static compression reduced the MapLibre transfer from 1,027,617 to 273,037
  bytes. Video byte ranges stayed uncompressed. MapLibre has separate raw and
  gzip limits. Other JavaScript chunks have a 500 kB limit. React's compiler
  opt-out and lint exception are scoped to the TanStack Virtual hook.
- The previous local executable hung after Chrome canceled video requests.
  A partial-read test reproduced the 20-second quit timeout. The corrected
  desktop app exited normally after the same Chrome sequence and 12 more
  canceled transfers. The Windows manual server also exited cleanly.

### Packaged upgrade and recovery

The [Windows bundle check](../packaging/check_windows_bundle.py) built a real
schema 7 catalog with the 0.2.2 code and ran the extracted ZIP twice. The
application had only Windows System32 on its search path. The desktop preserved
settings, favorites, a video marker and the old catalog backup. It waited for
explicit import. The test then checked tracks, a thumbnail, H.264 decoding,
HEVC proxy decoding, exact range bytes, quit after canceled playback, reopening,
and an undo that restored the incoming files byte for byte.

All 188 recorded build inputs matched the workspace. The isolated build
excluded a local, ignored Markdown file. All 22 bundled web assets matched the local
production build. The installer's compilation and checksum were checked.
The installer was never run.

| Local test build | SHA-256 |
| --- | --- |
| Build inputs | `2179d07cf68da7c0b5d53b024bea224187c3f239ab5b49f1a810dca27f117b7b` |
| GeoSorter-0.2.3-windows-x64.zip | `397e688ac94f020cdcfa0afd3ec4267ce46632913bc7dad7bd05528a4ed78a3e` |
| GeoSorter-0.2.3-windows-x64-Setup.exe | `fb6212e85fbb93af8fb57d921067bedcbbca3c2632608cbab14ec1eef24a0099` |
| release-manifest.json | `061c4be439001b314b9c0f89a457bf6e21ecaba4d7761de480562698a870a58c` |

## Release blockers at the time of this test

The [candidate verifier](../packaging/release_evidence.py) passed integrity
checks and refused distribution approval for the modified checkout. The
[release checklist](windows-preview-release.md#release-acceptance-record)
applies to a fresh build of the reviewed commit. These hashes identify the
temporary local test packages only.

1. Run the installer and ZIP on a clean Windows 11 standard account. Check
   setup, upgrade, relaunch, installer behavior while busy, uninstall and
   reinstall, folder dialogs, mapped drives, tray controls and playback.
2. Complete the source review for the [pinned FFmpeg 9.0.1 build](https://github.com/GyanD/codexffmpeg/releases/tag/9.0.1).
   The [former dependency pins](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/packaging/dependencies.json) identify the
   [upstream revision](https://github.com/FFmpeg/FFmpeg/tree/bf1b838f2ab88b4f8fd83443325c782ea0e0f7fa).
   The matching linked-library sources, notices, patches and build scripts
   still require collection and review against the binaries. Record the evidence
   against the exact hashes before sharing.
