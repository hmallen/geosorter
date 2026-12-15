# FFmpeg 9.0.1 for GeoSorter on Windows x64

GeoSorter runs FFmpeg and FFprobe as separate programs. This build of both
programs is free software under the GNU General Public License, version 3
or later. You may copy, modify and redistribute the tools under that
license. The tools come without warranty. The license is in `LICENSE`
in the tool directory and `notices/ffmpeg/COPYING.GPLv3` in the source ZIP.

Download **GeoSorter-FFmpeg-9.0.1-source.zip** beside the matching GeoSorter
installer or ZIP on the [release page](https://github.com/hmallen/geosorter/releases).
Check the SHA-256 against the entry in that release's `SHA256SUMS.txt`.
This source package covers the executables reporting `9.0.1-geosorter`.
Older Gyan builds use a different configuration and source set.

## What is included

- FFmpeg and FFprobe use the unmodified FFmpeg 9.0.1 sources. The configuration
  enables GPL components and version 3. It excludes nonfree features, networking
  and FFplay. The runtime includes the FFmpeg license texts and notices.
- VideoLAN x264 is statically linked for CPU H.264 encoding under GPL version 2
  or later. This combination uses GPL version 3 or later. zlib is also statically
  linked under its own permissive license.
- The five MIT-licensed nv-codec-headers interfaces support optional NVIDIA
  hardware acceleration. Clang compiles FFmpeg's CUDA kernels. The source
  archive includes the headers and their notices. NVIDIA drivers and the CUDA
  toolkit are not distributed with these tools. CPU encoding works without them.
- The toolchain uses the standard MinGW-w64 runtime and Windows system DLLs.
  See `notices/` for the MinGW-w64 and GCC notices and runtime exception,
  `config/toolchain.tsv` for exact Debian packages, and `config/*.dlls` for
  imported Windows DLLs. The optional GPU driver is loaded at runtime.
- The source ZIP contains the four original archives, scripts, notices and
  configuration. No patches were applied. `inventory.json` records hashes of
  the inputs, the binary archive and every runtime file. The GeoSorter packaging
  scripts are covered by the included GeoSorter MIT license.

## Rebuild from the source ZIP

Extract the whole source ZIP. On Linux x86-64 with Python 3.10 or newer and
a local Docker engine, run these commands in the extracted directory.

```sh
python3 build-scripts/build.py --output rebuilt --jobs 4
cd rebuilt
sha256sum -c SHA256SUMS.txt
```

The script verifies the **included** source archives. Docker needs network
access once to prepare a build image from a pinned Debian image and signed
package snapshots. Compilation runs without network access. To use an
already prepared toolchain, including for a fully offline rebuild, supply
`--image` with the local image ID printed by a prior run. The builder does
not need a GPU. For an unchanged rebuild, compare the resulting executable
hashes with `binary_files` in the original `inventory.json`.

To change a component, replace its archive in `sources/`, update its entry
and SHA-256 in `build-scripts/sources.json`, and rebuild. Adjust
`build-scripts/build.sh` as needed. The scripts and inputs are editable.
For a build from the GeoSorter repository use
`python3 packaging/ffmpeg/build.py` from the repository root. This mode
fetches the pinned archives and writes to `output/release-build/ffmpeg/`.

## Use or replace the tools

Extract the resulting Windows tools ZIP into an empty directory. Run
`ffmpeg\bin\ffmpeg.exe -version` and `ffmpeg\bin\ffprobe.exe -version`.
To use a modified build in a local copy of GeoSorter, quit the app, save
a backup of `_internal\tools\ffmpeg` outside the app folder and replace
that folder with the extracted `ffmpeg` directory. Keep both executables
in `bin`. Relaunch and check Settings & Help. The desktop requires a
working libx264 encoder. No signing key, online activation or special
installation program is needed. An app upgrade can replace local changes.
