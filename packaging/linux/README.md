# GeoSorter for Linux x86-64

This build includes the command-line program, Python runtime and map UI.
Keep the entire extracted folder together. You can move it or replace it
with a fresh extraction when upgrading. The Windows tray and setup wizard
are unavailable on Linux.

## First run

On Ubuntu 24.04, install the system media tools with

```sh
sudo apt update
sudo apt install ffmpeg libimage-exiftool-perl
```

Other glibc distributions need ExifTool 12.24 or newer and FFmpeg with
ffprobe, libx264 and AAC on `PATH`. Hugin is optional for panorama stitching.

From the extracted `GeoSorter` directory, run `./geosorter init-config`.
Open the file it prints (normally `~/.config/geosorter/geosorter.toml`).
Replace the two commented folder examples with your own absolute Linux
paths. For example, for a user named alex, set

```toml
inbox_path = '/home/alex/Pictures/Incoming'
library_root = '/home/alex/Pictures/Organized'
```

Create both directories first. Choose separate writable folders, with
neither inside the other. Start with an empty library and copies of your
media. If you already use GeoSorter, keep your existing configuration and
catalog together and back them up before upgrading. Skip `init-config` if
you already have a configuration.

Download and index the place names once, then start the local server.

```sh
./geosorter bootstrap
./geosorter serve
```

Open [the map](http://127.0.0.1:8000) in your browser. **Process Inbox**
moves the selected files into your library. To preview an import first, run
`./geosorter organize --dry-run` while the server is idle. Wait for work
to finish before pressing Ctrl+C to stop the server. On later launches,
run only `./geosorter serve`. See `./geosorter --help` for more commands.

## Files and licenses

The default catalog and place database live in `~/.local/share/geosorter`.
The default cache is in `~/.cache/geosorter`. XDG settings and configuration
overrides can change these paths.

GeoSorter is distributed under the MIT license (see `LICENSE`).
`release-manifest.json` lists build versions. Python and frontend license
files are under `third-party/`. Media tools are installed separately.
