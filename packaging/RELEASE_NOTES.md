GeoSorter organizes DJI photos and videos by place and local date, keeps related files together, and lets you browse the library on a map. This preview adds flight clip export and marker editing. It also improves import recovery and undo, keeps the file list available when the map fails, and updates the desktop and web interface.

**Back up the catalog, configuration, and original media before upgrading.** This version migrates the catalog to schema 8. Start with copies of your media. An import moves files into the organized library.

## Downloads

| Platform | What to download |
| --- | --- |
| Windows x64 | Run `GeoSorter-0.2.4-windows-x64-Setup.exe` or extract `GeoSorter-0.2.4-windows-x64.zip` into a fresh folder and run `GeoSorter.exe`. The application and installer are signed. |
| Linux x86-64 | Download `GeoSorter-0.2.4-linux-x64.tar.gz` and its `.sha256` file. Install ExifTool, FFmpeg, and ffprobe separately. |
| Source | GitHub provides the GeoSorter source archives below. The Windows media tools have separate source downloads listed below. |

On Windows, open GeoSorter, choose separate incoming and organized folders, then prepare the place data. Review the inbox before importing. Use **Quit GeoSorter** or the tray icon when finished.

On Linux, run these commands from the download directory.

```sh
sha256sum -c GeoSorter-0.2.4-linux-x64.tar.gz.sha256
tar -xzf GeoSorter-0.2.4-linux-x64.tar.gz
cd GeoSorter
./geosorter init-config
```

Set separate inbox and library paths in the generated configuration. Run `./geosorter bootstrap`, then `./geosorter serve` and open [the local interface](http://127.0.0.1:8000). See [Linux setup](https://github.com/hmallen/geosorter/blob/v0.2.4/packaging/linux/README.md) for details.

## Windows testing limits

**Untested on clean Windows 11 systems**

No clean Windows 11 machine was available for this pre-release. These seven scenarios remain untested on the signed packages in that environment.

- Fresh installation as a standard user
- First run from the extracted ZIP
- Upgrade from an existing installation
- Installer behavior while the application is running
- Uninstall and reinstall with existing user data
- Native file dialogs and system tray controls
- H.264 and HEVC playback, seeking, fullscreen, and offline browsing

[Automated Windows checks](https://github.com/hmallen/geosorter/actions/runs/52712921784) covered the build, a disposable catalog upgrade, playback requests, reopening, and undo. Clean-machine acceptance remains pending. Please report problems in [GitHub Issues](https://github.com/hmallen/geosorter/issues) and omit personal paths and location data.

## Checksums and media tool sources

Use `SHA256SUMS.txt` to verify the Windows downloads and their accompanying files. The Linux archive has its own checksum. The included `acceptance-template.json` is a blank test form.

The Windows packages include FFmpeg and FFprobe 9.0.1-geosorter under GPL version 3 or later. Download `GeoSorter-FFmpeg-9.0.1-source.zip` for the matching upstream sources, build scripts, configuration, and notices. Download `Image-ExifTool-13.59.tar.gz` for the matching ExifTool source.
