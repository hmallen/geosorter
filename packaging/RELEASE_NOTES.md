GeoSorter 0.2.4 Windows preview candidate

- Export clips from a flight and manage the video markers used to select them.
- The Windows application and web interface use the new GeoSorter branding.
- Version 0.2.4 includes the earlier 0.2.3 fixes below. Acceptance applies to the
  specific 0.2.4 binaries under review.

- Version 0.2.3 protects uploads, retries and undo from changed files and occupied
  paths. Interrupted groups keep their original metadata and sidecars. Rescan
  checks the library identity, accepted repairs retain the original backup, and
  the file list remains available when the map cannot load.
- Repair hides Delete when a missing tool or an I/O problem prevents a reliable
  diagnosis. Windows can also quit after the browser cancels video requests.
- This version upgrades the catalog to schema 8. Keep the pre-upgrade backup
  when switching between versions.
- Version 0.2.2 shows when detailed places are installed and prevents repeat
  downloads. Existing detailed-place databases are recognized without downloading
  again, including after restarting GeoSorter or installing another optional tool.
- Version 0.2.1 fixes video-repair downloads on fresh Windows installations by
  loading the bundled trusted certificates alongside the Windows certificate store.
- Open GeoSorter from the Start Menu or extract the ZIP and run GeoSorter.exe.
- Choose separate incoming and organized-library folders, then prepare city data.
- Setup never imports media automatically. Use Review inbox when ready.
- Settings & Help includes optional detailed place data, Hugin setup, video repair,
  connection checks, diagnostics, and a link to releases.
- Closing the browser leaves GeoSorter running. Use Quit GeoSorter or the tray icon.
- Upgrading and uninstalling keep your catalog, annotations, settings, and media.
- The ZIP uses the same per-user application data as the installer.

### FFmpeg source and notices

This preview includes FFmpeg and FFprobe 9.0.1-geosorter under GPL version 3
or later. The matching **GeoSorter-FFmpeg-9.0.1-source.zip** is in the assets
of this release, next to the installer and application ZIP. It contains the
source archives, build scripts, configuration and license notices. Verify it
with the included SHA256SUMS.txt. For ExifTool use Image-ExifTool-13.59.tar.gz.
Extract the application ZIP into a fresh folder when upgrading.

This candidate requires clean-machine acceptance and review of its
exact files before sharing. See docs/windows-preview-release.md.
