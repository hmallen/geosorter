# GeoSorter project review

## Update after the fixes

The local 0.2.3 candidate addresses all eight media findings below, manual-server
offline browsing, and the source lint and build warnings. The [regression
suite](../../../tests/test_media_integrity.py) now runs with normal test discovery.
The [initial validation](../../windows-preview-validation-0.2.3.md) covers
the media and shutdown fixes. The [FFmpeg review](../../ffmpeg-redistribution.md)
covers the replacement tools, reproducible sources, current Windows
rehearsal and the withdrawal of the 0.2.2 downloads. Clean Windows acceptance
is pending.

### Additional critical finding during repair testing

With `ffprobe` missing, an 8,448-byte playable MP4 in a disposable library
was marked unreadable. Confirming **Delete** removed the good file. The
[repair code](../../../src/geosorter/repair.py) now distinguishes confirmed
malformed media from tool and I/O failures. An inconclusive result cannot
authorize deletion. A stale **Remove entry** action cannot erase a reappearing
primary or a surviving sidecar. The [tests](../../../tests/test_media_integrity.py)
cover both the refusal cases and a genuine malformed recording.

### Windows shutdown after playback

Canceling video requests in Chrome could leave the Windows server waiting
indefinitely, even after it acknowledged Quit and finished all jobs. The
[packaged regression test](../../../packaging/check_windows_bundle.py)
reproduced the hang by closing a video while data was still arriving. Both
desktop and manual serving now use a Windows HTTP loop that releases those
connections. Quit still waits for media operations to finish.

## Original findings for 0.2.2

The linked source locations below point to the original review revision. The
results in this section describe the code before the fixes.

**December 15, 2026** · [`main` at `a081c93`](https://github.com/hmallen/geosorter/commit/a081c930a16f0898f5b357d5c86658baefe3077b) · Windows preview `v0.2.2`

**Hold wider rollout until import and undo reliably preserve the originals.**
I reproduced four ways to lose file contents during import or undo. For preview
use, work from a copy, wait for uploads to finish, keep independent backups of
the media and catalog, and avoid rescan while storage is unavailable. One test
lost bytes even though `verify-library` passed.

The original checks used disposable media.

## What worked in the reviewed build

GeoSorter has a working end-to-end workflow for DJI media. The Python service
groups captures, maps them to local dates and places, and records moves in SQLite.
The React app combines a map, time filters, trips, inferred flights, favorites and
timestamped video notes. Its Windows launcher adds first-run setup and bundled tools.

In Chrome, four test captures appeared on the map and in the file list. Two
six-second videos played as one flight. A saved marker reopened the second video
paused at 2.375 seconds on desktop and at a 390-pixel viewport. Both flight paths
loaded. An HEVC clip played through the CPU-generated H.264 proxy.

## Fix before trusting another import

| Priority | Observed behavior | Recommended correction and acceptance check |
| --- | --- | --- |
| Critical | **An upload can lose its final bytes.** Between two Windows volumes, I appended 10 bytes to the inbox video while GeoSorter copied its SRT. [Source deletion](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/move_engine.py#L403-L418) removed the 8,073-byte input. The 8,063-byte copy passed verification against the earlier hash. | Claim stable inputs before moving them. Detect a changed or replaced source before deleting it, stop the group and preserve the newer bytes. Test appends and same-size replacements. |
| Critical | **Retry can delete the last good copy.** After a video copied successfully and its SRT failed, removing or replacing the video at the destination left the [verified move](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/move_engine.py#L173-L184) intact. Retry [deleted the source](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/organize.py#L859-L868) and reported success. | Recheck the logged destination, intended path and SHA-256 before resuming deletion. Recopy a missing file from a matching source. Preserve both versions on a conflict. Verify the entire group before deleting any source. |
| Critical | **Import overwrites unindexed files.** I placed different bytes at the expected destination with no catalog row. [Collision resolution](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/organize.py#L182-L202) accepted it. Both [copy](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/move_engine.py#L227) and [rename](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/move_engine.py#L384) replaced those bytes without warning. | Check all primary and companion destinations against disk and catalog. Use a collision-safe publish operation so a file appearing after the check also survives. Suffix the group consistently or return a conflict. |
| Critical | **Undo deletes edits.** When the inbox had a fresh copy of the original and the library held different bytes, [Undo](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/undo.py#L141-L151) removed the edited version and reported a successful restore. | Check both copies before removing either. An edited destination must produce a conflict, leave both files intact and retain recovery records. |
| High | **Rescan can erase the catalog for an unavailable drive.** Renaming the test library out of reach made [Rescan](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/rescan.py#L82-L124) prune two captures, one companion link and all three move rows. Media stayed on disk. | Check root availability and identity, distinguish missing files from I/O errors, stage the proposed changes and abort on disconnect before committing. Test startup and mid-scan loss alongside a genuinely deleted file. |
| High | **Restart can split a capture.** After the SRT moved first, a retry with fixed GPS lost its [companion link](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/organize.py#L929-L939) even though both hashes passed. With GPS only in the SRT, retry created an organized row and a quarantined row for one video. One pointed to a missing file. | Resume the saved group, paths and batch before extracting metadata again. Require one row, one playable video, a linked SRT, [`has_track`](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/api.py#L498-L506) and a working group undo after either move strategy. |
| High | **Reused card paths silently skip new content.** A second file with different bytes at the same inbox path showed one import in preview and zero on execution. It stayed in the inbox without a warning. [The skip check](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/move_engine.py#L94-L101) uses only the path and runs [before extraction](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/organize.py#L497-L508). | Match path and current content. Treat changed bytes as a new capture, including for collision handling. Make diagnosis, preview and execution agree. Test two card dumps with the same path and timestamp. |
| High | **Accepted repairs fail verification and location assignment.** [Acceptance](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/repair.py#L968-L976) updates `files.sha256` while [verification](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/organize.py#L987-L1007) and [relocation](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/src/geosorter/retag.py#L227-L248) still use the original move digest. A valid replacement stayed in No-GPS. | Record the accepted destination hash and preserve the original hash and backup separately. Test accept → verify → assign → undo, with an explicit choice of which version Undo restores. |

### What to test after a fix

A completed move row, intact bytes and a usable catalog entry are three different
things. The [existing restart test](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/tests/test_organize.py#L899-L940)
checks counts and file hashes. It can pass even when there is no SRT link.
Check all three conditions after an interruption, then open the capture and undo the batch.

I also repeated the retry failure through the unmodified CLI between two distinct
Windows volumes. With the committed `h265_tiny` pair, I blocked the SRT staging
path, observed the failed import, cleared the obstruction and removed the temporary
destination MP4. The retry exited 0. Neither video copy remained.
`verify-library` exited 1 with one of two files missing. No personal media was involved.

## Browser and release findings

- **Offline file list in manual server mode.** Blocking the CARTO style in Chrome
  left four captures available through the API but an empty list, while the marker
  browser still worked. Restoring connectivity and reloading brought all four back.
  The [fallback](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/frontend/src/App.tsx#L327-L330) and
  [unavailable-map message](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/frontend/src/App.tsx#L501-L503) depend on desktop
  settings. Use the same fallback for `serve` and return to viewport filtering on
  recovery. The [README](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/README.md#L82) names OpenFreeMap, whereas
  [the client](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/frontend/src/basemaps.ts#L7-L22) uses CARTO and Esri.
- **Release evidence is incomplete.** The [Windows workflow](https://github.com/hmallen/geosorter/actions/runs/34434520383)
  succeeded and v0.2.2 was a public prerelease at the time of review.
  Its [archived manifest](../../ffmpeg-redistribution.md#withdrawn-022)
  matches the reviewed commit. It records clean-machine acceptance as `NOT RUN`
  and redistribution source review as `PENDING`. The [builder](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/packaging/build_release.py#L155-L163)
  sets these defaults. The [checked-in record](../../windows-preview-validation.md)
  covers 0.2.0, and the public asset list had an ExifTool source archive but no equivalent
  FFmpeg build materials. Confirm any separate evidence and complete the project's
  [release checklist](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/docs/windows-preview-release.md#L123-L148) against the exact
  installer and ZIP hashes before wider distribution.

## Verification record

| Check | Result |
| --- | --- |
| Clean tracked snapshot, locked Python 3.13.11 environment | 736 backend tests passed. Four skipped for Hugin or local-only DJI fixtures. |
| Node 24.12.0, clean `npm ci` | 361 tests passed across 34 files. TypeScript and production build passed. Vite flagged MapLibre and panorama chunks over 500 kB. |
| Lint | ESLint passed with one [TanStack Virtual warning](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/frontend/src/components/FileListPanel.tsx#L222). An additional Ruff 0.12.0 scan found eight issues, all in tests, including an [unimported `pytest` in a failure callback](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/tests/test_move_engine.py#L487). |
| Focused media checks | **13 failed and one control passed** on Python 3.13 and 3.14. The failures cover eight distinct issues. The unchanged-copy retry passed. These checks were outside default test discovery. |

From a source checkout with the [development prerequisites](https://github.com/hmallen/geosorter/blob/a081c930a16f0898f5b357d5c86658baefe3077b/README.md#install-from-source), rerun the expanded checks through the original [test entry point](media_checks.py) with

```powershell
uv run --locked python -m pytest -q docs/reviews/2026-12-15/media_checks.py --tb=short
```

The checks use temporary directories, injected failures, bundled test fixtures and
a staged valid repair output. They do not invoke untrunc. The browser used the
source build with ExifTool 13.59 and FFmpeg 8.0.1. The public package pins FFmpeg
9.0.1. Clean-machine installation, upgrades, physical NAS disconnection, real
drone footage and packaged playback remain unverified here.
