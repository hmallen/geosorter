<h1>
  <a href="docs/brand/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/brand/geosorter-logo-reverse.svg">
      <img src="docs/brand/geosorter-logo.svg" alt="geosorter" width="332">
    </picture>
  </a>
</h1>

geosorter is a local-first DJI media organizer and browser. It extracts capture
metadata, resolves each capture to a place and local date, moves related files as a
unit, and presents the resulting library on an interactive map.

It supports photos, videos, hyperlapses, DJI panorama sets, SRT flight tracks,
no-GPS recovery, HEVC playback proxies, and optional Hugin panorama stitching.

![geosorter map and library interface](docs/images/geosorter-map-library.png)

_Screenshots use a small synthetic library; the interface is the real application._

The media viewer keeps the capture's place and local time visible while providing
previous/next navigation through the currently displayed files.

![geosorter media viewer](docs/images/geosorter-media-viewer.png)

The Locations panel provides a quick way to search the library and move the map to a
place.

<img src="docs/images/geosorter-locations.png" alt="geosorter Locations panel" width="380">

## Install and run on Windows

**[GeoSorter 0.2.4 pre-release](https://github.com/hmallen/geosorter/releases/tag/v0.2.4)** includes the signed Windows installer and ZIP. Clean Windows 11
acceptance is incomplete. Read the seven untested scenarios in the release notes
and test with copies of your media. The project withdrew the 0.2.2 downloads
while its [FFmpeg source review](docs/ffmpeg-redistribution.md#withdrawn-022) remains
open. That version also has [known import and undo risks](docs/reviews/2026-12-15/README.md).
Keep independent copies of your originals.

The Windows x64 desktop preview includes the Python runtime, built web interface,
ExifTool, FFmpeg, and ffprobe. You do not need to install Python, uv, Node.js, or
these media tools separately to use a packaged build.

See [Releases](https://github.com/hmallen/geosorter/releases) for available builds.
Preview packages come in two forms:

- **Installer:** run `GeoSorter-<version>-windows-x64-Setup.exe`, then open
  **GeoSorter** from the Start menu or the optional desktop shortcut.
- **ZIP:** extract the entire `GeoSorter-<version>-windows-x64.zip` archive, then
  run `GeoSorter.exe` inside the extracted `GeoSorter` folder. Keep the accompanying
  files and folders together.

GeoSorter starts its local server and opens your default browser automatically.
The desktop launcher currently supports Windows only. You can also run the web
server with the [Linux build](#install-and-run-on-linux), with
[Docker Compose](#run-with-docker-compose) or [from source](#install-from-source).

### First launch

1. Select **Set up a new library**.
2. Choose your **Incoming media** folder and an empty **Organized library** folder.
   The folders must be separate; neither can contain the other. Use **Create folder
   at this path** if you need a new destination, then **Save folders & continue**.
3. Select **Download & prepare place data** to download and index city and region
   names. This step requires an internet connection.
4. Select **Review inbox** to inspect incoming captures and start an import, or
   **Open library** to browse. Setup saves your choices and prepares data; it does
   not import or move your media automatically.

If you already use GeoSorter, select **Use existing GeoSorter configuration** and
choose your original `geosorter.toml` to retain its catalog, annotations, and media.
A populated media folder without its GeoSorter catalog cannot be adopted as a new
library. Connect any missing drives before continuing.

### Everyday use and updates

Open GeoSorter from its shortcut or extracted executable whenever you want to use
it. Launching it again reopens the running instance. Closing the browser tab leaves
GeoSorter running; use **Settings & Help → Quit GeoSorter** or **Quit** on its
system tray icon to stop it. If work is active, choose **Quit when finished**.

**Settings & Help** lets you change the incoming folder while idle, check connections
and tools, and export diagnostics. Under **Extras**, you can download detailed
parks, peaks, and lakes, locate an optional Hugin installation for panorama
stitching, or install video repair support. Library relocation is not available in
this preview.

Updates are manual: quit GeoSorter and wait for active work to finish, then install
the newer preview or extract its ZIP into a new folder. Settings and the catalog
are stored in per-user application data and are shared by the installer and ZIP.
The ZIP is not a self-contained portable library. Updating or uninstalling the
application preserves your settings, catalog, and media.

See [Windows preview status and release checks](docs/windows-preview-release.md).
The 0.2.4 pre-release uses a source-built FFmpeg and FFprobe. The matching
`GeoSorter-FFmpeg-9.0.1-source.zip` contains the sources, notices and build
scripts for those two tools. See the [redistribution review](docs/ffmpeg-redistribution.md)
for the separate status of 0.2.2. Extract application ZIPs into fresh folders.
This version includes the 0.2.3 fixes. Back up your catalog before upgrading.
The desktop saves an additional backup before migrating to catalog version 8.
For a source or CLI upgrade, close GeoSorter and back up the catalog and
configuration yourself before running the new code.

The map uses CARTO Dark Matter by default and Esri World Imagery for satellite
view. These backgrounds need an internet connection. If the map is unavailable,
the file list shows all local captures that match your filters. Choose **Retry map**
to return to the current viewport when the connection is back.

## Install and run on Linux

The native x86-64 build includes the CLI, Python runtime and map UI. It uses
your system's ExifTool, FFmpeg and ffprobe. The 0.2.3 archive has been tested
on Ubuntu 22.04 and 24.04. Download the Linux `.tar.gz` archive and the matching
`.sha256` file from the [0.2.4 pre-release](https://github.com/hmallen/geosorter/releases/tag/v0.2.4).
In the download directory, verify and extract the archive.

```sh
sha256sum -c GeoSorter-0.2.4-linux-x64.tar.gz.sha256
tar -xzf GeoSorter-0.2.4-linux-x64.tar.gz
cd GeoSorter
```

Follow the included [Linux setup instructions](packaging/linux/README.md)
to install media tools, set your folders and prepare place data. Launch with
`./geosorter serve` and open [http://127.0.0.1:8000](http://127.0.0.1:8000).

### Build the Linux archive

The [workflow](.github/workflows/linux-release.yml) runs on pushes to `main`,
`v*` tags, pull requests to `main` and manual dispatch. A version tag must match
`pyproject.toml` and the packaged CLI. The workflow tests the extracted archive
before uploading it to Actions. Pull requests test the archive without uploading it.
Publishing a GitHub Release is a separate step.

To build from a clean checkout on x86-64 Linux with glibc, install uv,
Python 3.13, Node.js 24, npm, binutils and the media tools. Then run

```sh
uv run --locked --python 3.13 --group release python packaging/build_linux_release.py
uv run --locked --python 3.13 --group release pytest -q tests packaging/linux/test_bundle.py
npm --prefix frontend run test
```

The archive and checksum are in `output/linux-releases/`. The smoke test uses
copies of the offline fixtures and a temporary catalog.

## Run with Docker Compose

Use Docker with Linux containers and Compose v2 or newer. The image builds the
web interface and includes Python, ExifTool, FFmpeg, ffprobe and Hugin. It uses
CPU video encoding. The Windows tray, setup wizard and optional untrunc repair
tool are unavailable in this image.

For a trial, create two folders in the repository root. In PowerShell, run
`New-Item -ItemType Directory -Force docker-data/inbox,docker-data/library`.
In a Linux shell, run `mkdir -p docker-data/inbox docker-data/library`.

For a permanent library, choose folders outside the checkout before importing.
Set their paths in a local `.env` beside [compose.yaml](compose.yaml). This
example uses Windows paths.

```dotenv
GEOSORTER_INBOX=D:/Drone/Incoming
GEOSORTER_LIBRARY=D:/Drone/Organized
GEOSORTER_PORT=8000
```

Both host folders must exist and be writable. Keep them separate, with neither
inside the other. Start with an empty library and copies of your media. Docker
creates its own catalog and cannot adopt a populated Windows library by mounting
the folder. On Linux use absolute Linux paths. The container runs as a non-root
user with ID 1000 by default. If your ID differs, set `GEOSORTER_UID` in `.env`
to your non-root user ID (`id -u`) before the first build.

From the repository root, run

```sh
docker compose up --build --wait
```

The first start downloads and indexes GeoNames. Check progress with
`docker compose logs -f`. Open [http://127.0.0.1:8000](http://127.0.0.1:8000)
or use your chosen port. Compose publishes only on localhost. **Process Inbox**
imports the files you select and removes verified originals from the inbox.
Startup alone never imports media. To preview an import while the app is idle,
run `docker compose exec geosorter geosorter organize --dry-run`.

The `state` volume holds the configuration (`/data/geosorter.toml`), catalog,
place database and local cache. The host folders appear as `/inbox` and
`/library`. Keep the same library mount and volume together across upgrades.
Wait for jobs to finish, then use `docker compose down` to stop. Back up the
volume and media before upgrading. **`docker compose down -v` deletes the
catalog, annotations and settings.**

To require an [admin login](#admin-password-and-network-access) for changes, run
`docker compose exec geosorter geosorter set-admin-password` and then
`docker compose restart`. Media and GPS locations remain readable without a login.

### Prebuilt Docker image

The [Docker workflow](.github/workflows/docker.yml) publishes a Linux x86-64
image to [GitHub Container Registry](https://github.com/hmallen/geosorter/pkgs/container/geosorter)
after the Linux build, application tests and Compose smoke test pass on `main`.
The workflow summary lists the verified digest for
each tag. Pull request checks never publish images.

If the package is private, sign in to `ghcr.io` with an account that has read
access before pulling. To start or update GeoSorter with the same folders
and state volume, run this command from the repository root.

```sh
docker compose -f compose.yaml -f compose.ghcr.yaml up --no-build --pull always --wait
```

This pulls `ghcr.io/hmallen/geosorter:latest` by default. To select a specific
commit, set `GEOSORTER_TAG=sha-<full-commit-SHA>` in `.env`. The prebuilt image
uses UID 1000. Keep the local build if you need a custom UID.

## Install from source

### Requirements

- Python 3.13 or newer
- [uv](https://docs.astral.sh/uv/) for the recommended Python workflow
- Node.js and npm to build or develop the web interface
- ExifTool 12.24 or newer for DJI photo and video metadata
- FFmpeg and ffprobe for inspection, posters, previews, HEVC proxies, and clip
  export. Export needs the `libx264` encoder and AAC for clips with sound.
- Optional: Hugin CLI tools for stitched panorama heroes

ExifTool, `ffmpeg`, and `ffprobe` must be available on `PATH`. Hugin can be on
`PATH` or configured with `hugin_bin_dir`.

### Build and launch

From a clone of this repository, install dependencies and build the interface:

```bash
uv sync
npm --prefix frontend ci
npm --prefix frontend run build
```

The frontend build is written to `src/geosorter/webui`, where the Python server can
serve it on the same origin as the API.

On Windows, start the desktop launcher and follow the first-launch steps above:

```bash
uv run geosorter desktop
```

To open an existing configuration explicitly:

```powershell
uv run geosorter desktop --config "C:\path\to\geosorter.toml"
```

Desktop launch uses `--config`, then its saved desktop selection, then the platform
user configuration path. It does **not** discover `./geosorter.toml` or use
`GEOSORTER_CONFIG`. Use the explicit command above when switching from a
repository-local configuration. **Settings & Help → Configuration location** shows
the active desktop configuration path.

The following manual configuration and bootstrap commands are for command-line
use or running the server directly. Desktop setup handles these steps for you.

## Configure for command-line use

Create a starter configuration:

```bash
uv run geosorter init-config
```

The command prints the path it created. Edit at least these two values:

```toml
inbox_path = 'D:\Drone\Inbox'
library_root = 'Z:\DroneLibrary'
```

- `inbox_path` is the folder to scan for new card dumps or uploads.
- `library_root` is the organized destination and may be a local disk, mapped drive,
  or NAS path.
- The index, GeoNames database, and thumbnail cache default to local user-data/cache
  directories rather than the media library.

See [`geosorter.example.toml`](geosorter.example.toml) for cache tiers, duplicate
handling, GPS inference, panorama settings, HEVC proxy warming, and other optional
settings.

Ordinary CLI commands (including `serve`, but excluding `desktop`) resolve
configuration in this order:

1. `--config PATH`
2. `GEOSORTER_CONFIG`
3. `./geosorter.toml` in the current directory, when it exists
4. the platform-specific user configuration directory

For a repository-local config, create `geosorter.toml` at the checkout root and
run commands from there — it is picked up automatically (or pass `--config` to
target it from anywhere):

```bash
uv run geosorter organize --dry-run
```

The local `geosorter.toml` is ignored by Git because it normally contains personal
paths.

## Bootstrap place data from the command line

Before the first import, download and index the GeoNames city/admin data:

```bash
uv run geosorter bootstrap
```

To also prefer nearby named parks, peaks, and hydro features over a distant town:

```bash
uv run geosorter bootstrap --features
```

`--features` downloads the much larger GeoNames `allCountries` dataset. Bootstrap is
normally a one-time operation.

## Organize media from the command line

Desktop users can import through **Review inbox** or **Process Inbox**. To import
from a source installation's command line, use the commands below.

Start with the read-only diagnostics and dry run:

```bash
uv run geosorter diagnose-inbox
uv run geosorter organize --dry-run
```

When the proposed destinations look correct, run the import:

```bash
uv run geosorter organize
```

The first destructive run asks for confirmation. Captures are filed under:

```text
<library_root>/<Place>/<YYYY-MM-DD>/<YYYY-MM-DD>_<HH-MM-SS>_<DJI filename>
```

GeoSorter groups primary media with DNG, LRF, SRT, panorama frames, and retained
hyperlapse frames. Wait for uploads to finish before starting an import. Windows
blocks writers while GeoSorter verifies files for removal. POSIX locks are advisory
and some network shares provide limited locking or file identity information.

### Recovering an interrupted import

- **Retry** by running `organize` again with the same folders and catalog. GeoSorter
  resumes the saved capture, including sidecars already moved. It can replace a
  missing verified copy from the matching inbox file. An occupied destination
  gets a shared suffix for the capture or a conflict if it was reserved earlier.
- **If a file changed**, keep both versions. Review the reported paths before
  trying again. If an upload finished during copying, a retry may leave the earlier
  copy in place and file the completed group under a fresh name.
- **Verify** with `uv run geosorter verify-library`. This checks recorded files and
  companion links. Resolve missing, changed or incomplete records before deleting
  backups. A successful check cannot identify files lost before cataloging.
- **Undo** checks each capture as a group and stops on conflicting edits. For an
  accepted repair it returns the repaired video to the inbox. The original stays
  under `<library_root>/_repair/backups/`.
- **Repair** shows **could not verify** if a tool or drive fails. Check the
  connection and `ffprobe`, then scan again. **Remove entry** only clears the
  stale record for a missing primary. **Delete** removes the confirmed broken
  file and its linked companions after the import hashes are checked.
- **Rescan** only with the original library connected. If the drive identity cannot
  be confirmed, reconnect it and retry. An older catalog may need one matching
  indexed file restored from backup to confirm the folder.

Captures without a usable GPS location are quarantined instead of guessed. A nearby
capture can supply an inferred location when it falls within
`inference_max_gap_minutes`; otherwise the capture remains available in the
interface's No-GPS workflow.

## Run the server manually

For command-line or non-Windows use, configure and bootstrap as described above,
then start the local server:

```bash
uv run geosorter serve
```

Then open [http://127.0.0.1:8000](http://127.0.0.1:8000). Keep the terminal running;
press `Ctrl+C` there to stop the server. `serve` does not provide the desktop setup,
native folder dialogs, tray icon, or **Settings & Help** controls.

## Browse and manage the library

The main interface provides:

- Clustered map markers for GPS, inferred, manually assigned, and panorama captures
- Satellite and heatmap display modes
- A viewport-aware file rail grouped by day, month, or year
- Newest/oldest sorting and photo, video, panorama, and hyperlapse filters
- Photo viewing, video playback, panorama source-frame galleries, and flight tracks
- A searchable Locations panel that flies the map to a selected place
- Selective inbox imports, undo, rescan, no-GPS assignment, re-tagging, and panorama
  stitching for administrators

Click a map cluster to zoom in, a marker or thumbnail to open the viewer, or
**Locations** to jump directly to a named place. **Re-tag location** moves an
organized capture and its companions after you choose a new point on the map.

The **Process Inbox** panel scans the configured inbox and lets you import every
capture or only selected capture groups. Progress is shown in the toolbar, and the
library refreshes when the job finishes.

### Find a flight

Enable **Subgroup videos by flight** in the file list to see headings such as
**Boulder · Jul 4, 9:15 AM** and **2 clips · 12 s**. GeoSorter groups ordinary
videos that overlap or start within two seconds of the latest ending recording.
It uses the first capture's local clock and the most common named place, with
the earliest occurrence breaking ties. Missing details fall back to the date
or filename. A year, seconds or a number distinguish similar titles.

The title and recorded duration use the entire flight. Panning, filtering and
favorites change the visible count. Flight titles appear in the viewer and
marker search and update after a re-tag. Creating a title never renames a file.

### Manage video markers

In an organized video, **Add marker** pauses at the current position and opens a
timestamp-and-note editor. Enter seconds, `MM:SS`, or `HH:MM:SS` (fractional seconds
are supported), optionally add a note, and select **Save**. The video resumes only
if it was playing before the editor opened. Markers appear on the seek bar and in
the player's **Markers** list, where administrators can edit or delete them.
The same controls work in the flight-map video window and fullscreen.

The toolbar's **Markers** browser searches flight titles, filenames, places,
dates and notes across the library, including videos outside the current map or
filters. Select a marker to open its video paused at that timestamp. To remove a
marker directly, choose **Delete** beside it, check the filename, timestamp and
note, then choose **Confirm delete**. This removes the marker from **all
identical copies**. The videos are unchanged.

Everyone can view markers. Changes require an admin login when a password is
configured. Markers survive moves and re-imports. Include the local index
database in backups to preserve them.

### Export a clip across recordings

1. Open an organized video or jump to a marker, then choose **Export clip**.
   The initial selection covers up to five seconds on either side of the playhead.
2. Choose the **In point** and **Out point** recordings. Seek in the preview and
   choose **Set in** or **Set out**, enter a timestamp, or choose **Use marker…**.
   For example, select the approach in the first file and a crossing in the next.
   Cuts snap to the nearest frame. The out point is the first frame excluded.
3. Check **Clip sequence** and use **Preview join** or **Loop preview**. Flight
   membership is inferred. Check the order before confirming a join, especially
   for numbered DJI continuations without individual capture times. Gaps are
   skipped and overlapping footage from both files is retained.
4. Choose whether to include audio, then **Export MP4**. You can close the viewer,
   keep browsing, cancel the export or reload the same tab. Wait for encoding to
   finish before moving library files. Choose **Download MP4** to save `clip.mp4`.

Exports run locally from the original MP4 or MOV recordings. One clip can span
up to **16 consecutive files and 30 minutes**. Use ordinary 8-bit SDR H.264 or
HEVC video with the same resolution and constant frame rate. The result is an
H.264 MP4 with optional stereo AAC. Silent sections stay silent. Turn audio off
if a source's sound format is unsupported.

The download excludes source location tags, subtitles, flight telemetry and marker
notes. Visible landmarks, text in the picture and recorded sound can still identify
a location. The originals and annotations stay unchanged. Save the result before
quitting GeoSorter. Temporary downloads expire after 30 minutes and only the
three most recent completed exports are retained. See the [clip export details](docs/clip-export.md)
for formats, timing, storage and troubleshooting.

## Admin password and network access

The app is fully open when no admin password is configured. To make management
actions require a login:

```bash
uv run geosorter set-admin-password
```

With a password set, unauthenticated users can browse the library but cannot organize,
undo, rescan, assign locations, re-tag files, start stitches, change markers, or
create and download clips.

The server binds to loopback by default. Binding another address exposes the library's
media and GPS coordinates to that network:

```bash
uv run geosorter serve --host 0.0.0.0 --port 8000
```

The admin password protects management actions, not read access to the map and media.
Only use a non-loopback bind on a trusted network or behind an appropriate VPN/reverse
proxy.

## Useful maintenance commands

These commands use the source installation. Prefix each with `uv run` when running
from the repository. If you normally use the desktop app, pass the configuration
path shown in **Settings & Help** so the CLI operates on the same library.

| Command | Purpose |
| --- | --- |
| `geosorter diagnose-inbox` | Explain why each inbox file would organize, quarantine, or remain in place without changing anything |
| `geosorter undo` | Move the most recent organized batch back to the inbox |
| `geosorter undo --batch ID` | Undo a specific batch |
| `geosorter rescan --dry-run` | Preview stale index rows for files no longer present in the library |
| `geosorter rescan` | Remove those stale rows from the index; never deletes or moves media |
| `geosorter verify-library` | Check hashes, missing files, interrupted moves and companion links |
| `geosorter warm-proxies --all` | Pre-generate thumbnails, posters, and H.264 proxies for existing HEVC media |
| `geosorter clear-derived-cache` | Clear local thumbnails/posters/previews so they regenerate; keeps expensive proxies and stitches |
| `geosorter recover-collisions --dry-run` | Preview recovery for libraries affected by the historical recycled-filename collision |
| `geosorter restitch --dry-run` | Preview panorama heroes that need projection-aware re-stitching |

When using a non-default configuration, add `--config PATH` to the chosen command:

```bash
uv run geosorter verify-library --config geosorter.toml
```

## Development

Complete the source installation and CLI configuration/bootstrap above, then run
the backend and Vite development server in separate terminals:

```bash
uv run geosorter serve
```

```bash
npm --prefix frontend run dev
```

Vite proxies `/api` requests to the backend at `127.0.0.1:8000`.

Run the checks with:

```bash
uv run pytest
npm --prefix frontend run test
npm --prefix frontend run lint
npm --prefix frontend run build
```

With Docker running, `uv run pytest packaging/docker/test_compose.py` builds the
image and checks import, container recreation, HEVC playback and undo using
temporary folders, a separate volume and the small GeoNames fixture.

The Python package lives in `src/geosorter`, the React/TypeScript application lives in
`frontend`, and the higher-level architecture notes are indexed in [`wiki/index.md`](wiki/index.md).

## License

MIT. See [`LICENSE`](LICENSE).
