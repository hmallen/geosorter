# GeoSorter Windows preview: third-party software

The GeoSorter application is MIT licensed. Bundled programs retain their own
licenses. GeoSorter invokes the media tools as separate processes.

- Python: Python Software Foundation License. https://www.python.org/psf/license/
- ExifTool 13.59 by Phil Harvey: same terms as Perl (Artistic License or GPL).
  The full upstream Windows distribution is retained, including Perl, notices,
  and supporting files. The matching source archive accompanies release builds.
  https://exiftool.org/ and https://exiftool.org/install.html
- FFmpeg and FFprobe 9.0.1-geosorter are distributed under the GNU General
  Public License, version 3 or later, without warranty. You can modify,
  replace and redistribute them under those terms. See
  `_internal/tools/ffmpeg/LICENSE`, `README.txt` and `notices/`.
  This build links VideoLAN x264 and zlib and includes the MIT-licensed
  nv-codec-headers interfaces. It uses FFmpeg's native AAC encoder. NVIDIA
  drivers are optional and supplied separately.
- The matching **GeoSorter-FFmpeg-9.0.1-source.zip** is provided alongside
  the installer and ZIP on the [same release page](https://github.com/hmallen/geosorter/releases).
  It includes all four upstream archives, licensing notices, build scripts,
  configuration and replacement instructions. Use `SHA256SUMS.txt` from
  that release to verify the download. This package covers only the
  `9.0.1-geosorter` binaries. See [FFmpeg licensing](https://ffmpeg.org/legal.html)
  and the [GNU GPL v3](https://opensource.org/license/gpl-3.0).
- Python dependency license texts are collected in `third-party/python` by the
  release builder. Exact installed versions are in the release manifest.
- Frontend dependency license texts are collected in `third-party/frontend`.

For an internal test candidate, keep the matching source ZIP with the test
build. Public distribution requires the [acceptance record](https://github.com/hmallen/geosorter/blob/main/docs/windows-preview-release.md#release-acceptance-record)
for the exact installer, application ZIP and source archives.

Optional Hugin and untrunc are installed separately at the user's request from
their upstream projects and retain their accompanying license files.
