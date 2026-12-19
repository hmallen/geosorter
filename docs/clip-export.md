# Clip export

For the controls and a two-marker example, see [Export a clip across recordings](../README.md#export-a-clip-across-recordings).

![GeoSorter clip editor showing two recordings, cut points and a confirmed join](images/geosorter-clip-editor.png)

The example uses two six-second test recordings. Starting at 4.875 seconds in
the first file keeps 1.125 seconds. Ending at 2.375 seconds in the second gives
a 3.500-second clip, or 84 frames at 24 fps.

## Choosing the footage

The editor opens on the current video, even when you reached it through a
marker, a filtered list or a link. It offers two kinds of recording in order.

- **Indexed videos** belong to the same flight when their capture intervals
  overlap or the next starts within two seconds of the latest end. GeoSorter
  compares absolute instants using each capture's UTC offset. A video without
  a reliable indexed interval forms its own flight.
- **Numbered DJI parts** such as `DJI_0003_001.MP4` follow their primary in
  numerical order. They are companions in the import record, so they have no
  independent capture time or marker list. They appear in the clip editor even
  though the library counts their primary as one capture.

You can choose up to 16 consecutive recordings per export. For a long flight,
**Earlier recordings** and **Later recordings** start a fresh selection in the
adjacent section. Inspect the filenames and preview the sequence, particularly
if cameras were recording at the same time or file numbers jump.

**Preview join** loops up to two seconds on either side of a boundary. The
browser plays each source in turn and may pause while the next file loads.
An HEVC preview may have to wait for a cached H.264 copy. The export reads the
originals, removes gaps and retains both sides of an overlap without a crossfade.
The first frame at the out point is excluded. Intermediate recordings are used
in full. A cut must include at least one frame of each selected file.

## Supported originals

| Property | Requirement |
| --- | --- |
| Library | Organized, geolocated ordinary videos with verified import hashes |
| Container | MP4 or MOV |
| Picture | One 8-bit SDR H.264 or HEVC 4:2:0 track, progressive, unrotated, square pixels, even dimensions |
| Timing | Zero-based, constant 1–120 fps. All parts must have the same dimensions and frame rate. |
| Optional sound | One synchronized mono or stereo AAC, MP3, 16-bit PCM or 24-bit PCM track per recording, or silence |
| Length | Up to 30 minutes across 1–16 recordings |

The CPU encoder creates a new H.264 MP4. When **Include audio where available**
is checked and any selected file has sound, GeoSorter mixes to stereo AAC at
48 kHz and inserts silence for parts without a soundtrack. Turn off audio to
use a recording with unsupported sound. HDR, 10-bit video, variable frame
rates, hyperlapses and quarantine files are outside this workflow.

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| No **Export clip** button | Open an ordinary organized video and log in if a management password is configured. |
| The source changed or moved | Reconnect the original drive and reload the library. Select the cut again after a re-tag, repair or undo. Run `geosorter verify-library` if hashes disagree. |
| The recording cannot be inspected | Check drive access and that `ffprobe` can read the file. The encoder also needs `ffmpeg` with libx264 and, for audio, AAC. |
| A library operation is busy | Wait for the active move or export to finish. Only one clip can encode at a time. |
| Checking originals takes a while | Every selected file is checked against its catalog hash, including bytes outside the requested interval. Large files on a network drive can take longer. |
| Low disk space | Free space on the machine running GeoSorter or select a shorter interval. The temporary output and the downloaded copy both need space. |
| Download unavailable | Start a new export. Save the MP4 before dismissing the result, quitting GeoSorter or restarting the server. |

## Storage and privacy

The service writes into a separate per-job folder under
`geosorter-clip-exports` in the cache or system temporary directory, outside
the library and inbox. It checks the source identities, output tracks, frame
count, duration and metadata before making the file available. Cancelled
or failed renders have no download. After an abrupt shutdown the next
export checks for abandoned job files older than 24 hours.

Downloads expire after 30 minutes, when displaced by three newer results, or
when the server stops. An active transfer can finish. The same tab remembers
the job ID through a reload. The saved MP4 belongs to you and does not expire.

The MP4 contains picture and optional sound only. GeoSorter drops source
metadata, chapters, sidecar files, telemetry, subtitle tracks and marker notes.
Review the picture and audio before sharing. Recorded voices, landmarks and
burned-in text remain visible or audible. An admin password restricts clip
operations. Ordinary library browsing and original media access retain the
existing [network access rules](../README.md#admin-password-and-network-access).
