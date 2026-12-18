# Three features for GeoSorter

**Proposed sequence after the [media integrity fixes](README.md)** · December 15, 2026

Make the current marker and flight workflows easier to use, then let a pilot
turn a marked moment into a shareable video without leaving GeoSorter. Each
feature maps to an open request. The scope and estimates below are proposals
for one developer familiar with the codebase, including testing. The issues
contain titles only. Estimates exclude the integrity fixes and release signoff.

| Order | Feature | Suggested effort | User outcome |
| --- | --- | --- | --- |
| 1 | [Delete from the Markers panel](https://github.com/hmallen/geosorter/issues/180) | 1–2 days | Clean up a shared marker without opening the video. |
| 2 | [Automatic flight titles](https://github.com/hmallen/geosorter/issues/176) | 3–5 days | Identify a flight by place and local time across the library. |
| 3 | [Clip export across split recordings](https://github.com/hmallen/geosorter/issues/170) **· high impact** | 4–6 weeks | Export one playable MP4 from a moment spanning several DJI files. |

## 1. Delete from the Markers panel

Today a marker row [opens the player](../../../frontend/src/components/MarkersPanel.tsx#L23-L32).
A user must then open the player's marker list to delete it. Put a separate
**Delete** action beside each jump button for users with management access.

- Pass the existing `isAdmin` state and [`useVideoMarkers.remove`](../../../frontend/src/useVideoMarkers.ts#L64-L74)
  through [App](../../../frontend/src/App.tsx#L723-L725). Reuse the existing
  [DELETE route](../../../src/geosorter/api.py#L830-L839) and the player's
  [confirmation behavior](../../../frontend/src/components/VideoPlayer.tsx#L257-L270).
- Confirm with filename, timestamp and note. Explain that the marker is shared
  by identical copies. Keep the search, scroll position and keyboard focus.
  Disable repeated submissions and show errors on the affected row.
- **Acceptance.** A viewer cannot delete. An administrator can cancel or confirm
  without opening playback. A successful deletion disappears from both lists and
  the seek bar after reload. A failed request leaves the row retryable. Refresh
  a stale list if another client already removed the marker. Test keyboard and
  touch at 390 pixels, with and without an admin password.

## 2. Automatic flight titles

A 12-second test flight appeared as “Flight · July 4, 2024 · 9:15–9:15 AM”.
Use **Boulder · Jul 4, 9:15 AM** as the heading and **2 clips · 12 s** as
secondary text. Keep the original filenames accessible.

- Generate a title from the most frequent named `place_string` across the full
  flight. Break ties by earliest member. Use capture-local start time, append
  seconds or an ordinal when headings collide, and fall back to date or filename
  for missing data. Sum recorded durations for the subtitle.
- Compute titles once from [the full catalog](../../../frontend/src/App.tsx#L317-L321)
  using [flightGroups.ts](../../../frontend/src/flightGroups.ts#L159-L252).
  Map them to member IDs so panning and filtering preserve the title. Show
  filtered counts separately. Reuse the title in flight headers, Now Playing
  and marker search. Keep grouping rules and media paths unchanged.
- **Acceptance.** Test duplicate names, missing place or time, tied places,
  midnight and time-zone changes. Switching filters must preserve the name
  and reflect the visible count. Re-tagging should refresh the name after a
  library reload. No network request or database migration is required.

## 3. Clip export across split recordings

A pilot marks a river crossing on the second recording. The approach starts in
the first. From **Export clip**, the pilot sets an in point in the first file,
uses the marker as the out point, previews the join and downloads one MP4.
This extends GeoSorter from finding a moment to delivering it without a
separate editor. Originals, sidecars and annotations remain untouched.

### Delivery milestones

1. **One source and a preview, week 1.** Add **Set in**, **Set out** and
   **Use marker** to the viewer. Display duration, source filenames and a
   looped preview. Start with ordinary organized SDR videos. Send file IDs
   and bounded time ranges to an administrator-only API. Resolve original
   media on the server, validate times and capture the file identities.
2. **Reliable single-file export, weeks 2–3.** Add a bounded export worker
   to [JobManager](../../../src/geosorter/jobs.py#L254-L342) with progress,
   cancellation and desktop quit tracking. Use FFmpeg on the originals,
   encode H.264 with optional AAC, omit telemetry and source location tags,
   and default to a neutral filename. Write to a unique temporary output
   outside the library. Verify streams and duration before a protected
   download. Handle low disk space, changed inputs, interrupted jobs and
   expired downloads. Ship this milestone independently if useful.
3. **Cross-file cuts and qualification, weeks 4–6.** List ordered inputs and
   translate the flight selection into per-file ranges. Flight membership is
   [inferred by timing](../../../frontend/src/flightGroups.ts#L223-L252).
   Show gaps and overlaps and require explicit confirmation of the join.
   Trim and reset timestamps before concatenation. Normalize compatible
   streams and explain unsupported HDR, resolution or audio combinations
   before starting. Test Windows CPU playback, long files, mapped storage,
   cancellation and simultaneous library moves.

### Evidence and release criteria

A standalone FFmpeg 8.0.1 experiment cut from **4.875 s** in one six-second
recording through **2.375 s** in the next. Both a video-only pair and a mixed
H.264/HEVC pair with AAC produced **84 frames at 24 fps, or 3.500 s**. The
audio stream measured 3.500 s. Comparing each decoded frame to nearby source
frames found the expected frame at all 84 positions in each output. The audio
waveform matched best at zero sample offset around the join. Input hashes were
unchanged and the seeded title and location tags were absent. This establishes
feasibility with synthetic media. GeoSorter has no export implementation yet.

For release, verify the first and last frame and the join to within one frame
on supported constant-frame-rate inputs. Check audible sync across the join
and include silent and non-keyframe cuts. Test output in Chrome and a Windows
player using the packaged FFmpeg build. A canceled or failed job must leave
no downloadable partial file or changed source. Reject stale selections after
undo, re-tag or repair. Confirm no SRT, GPS tags or marker notes are included
by default. Visible details in the footage can still reveal a location.
