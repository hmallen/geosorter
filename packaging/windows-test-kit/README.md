# GeoSorter Windows 11 test kit

**For internal testing only.** A kit labeled `rehearsal` came from a modified
checkout. Use it to practice the steps. Only evidence from the exact clean
`candidate` under review can support a release. Never transfer results to a
different build. For a signed candidate, expect a valid timestamped signature
on Setup and on GeoSorter.exe with the same publisher. Unsigned practice
builds are labeled during verification.

Use a disposable, licensed Windows 11 x64 snapshot with a standard user and
Chrome as the default browser. Keep personal media, cloud sync and production
shares disconnected. Start with no GeoSorter data, Python, Node, FFmpeg or
ExifTool installed. Use a guest without NVIDIA acceleration for the CPU test.
Allow network access for the initial place data download. Revert to the same
pristine snapshot for each of **Installer**, **Zip** and **Upgrade**.

## Check the kit before opening any application

1. Compare `Get-FileHash -Algorithm SHA256 .\<kit>.zip` with the checksum
   supplied by the build owner. A checksum detects changes. Confirm the
   origin separately. Extract the entire kit to a short, writable path such
   as `C:\QA\kit`. Retain the archive and checksum.
2. Open a standard Windows PowerShell window in the extracted kit. Run
   the commands below. Set `$case` to the scenario name each time.
   Verify checks every candidate, guide and media file in `kit.json`. For
   signed builds it checks Setup's publisher and timestamp. CheckApp checks
   the installed or extracted GeoSorter.exe hash, publisher and timestamp.
   Allow Windows to validate the certificate chain before offline tests.
   Prepare checks the environment and makes working copies in a new folder.
   Verify machine cleanliness manually too. Store aliases and programs
   outside PATH can give misleading results.
3. Stop on any unexpected error. Keep the machine's security settings intact.
   If Windows blocks any files or scripts, record the blocker. A tester
   can also compare SHA-256 values in `kit.json` manually, create the two
   empty folders below and copy all five files from `media` into the inbox.
   Do not use that original folder as the app's inbox.

```powershell
$case = 'Installer'  # or 'Zip' or 'Upgrade'
.\Test-GeoSorter.ps1 -Phase Verify
.\Test-GeoSorter.ps1 -Phase Prepare -Case $case
```

Each scenario uses `runs\<case>\Inbox ü` and `runs\<case>\Library ü`.
The helper never launches Setup, starts the app, changes policy, edits a
catalog, uninstalls software or submits acceptance. The separate
`-Phase Rehearse` skips machine checks and only stages disposable files.
It cannot establish a clean-machine result.

## Run each scenario

- **Installer** — Run the candidate Setup in `candidate\`. Keep its default
  per-user location. Decline automatic launch at the end. Check the installed
  files with the command below, then open GeoSorter from Start.
- **Zip** — Extract the full candidate application ZIP to a fresh folder
  outside `candidate\`. Check that copy with the second command below. Run
  its `GeoSorter.exe`. Never run it inside the ZIP.
- **Upgrade** — Use a separately held, approved 0.2.2 baseline. That installer
  is intentionally absent from this kit. If unavailable, leave the scenario
  pending. After Prepare, install the baseline, complete steps 1–3 below
  using the Upgrade folders and quit. Snapshot the populated VM. With the
  old app open, attempt the new installation. It must refuse replacement.
  Exit Setup, quit the old app normally and retry. Check the updated folder.
  Verify no stock `ffplay.exe` remains. Old help pages and presets may
  remain. Reopen and confirm paths, media, favorite and marker survive.
  Check for a new `index.db` and `geosorter.toml` backup pair under
  `%LOCALAPPDATA%\geosorter\desktop\backups`. Do not run 0.2.2 on the new
  catalog. For the recovery test use another snapshot of the populated VM,
  make its disposable catalog drive unavailable before launch and confirm
  the app requests recovery without replacing the catalog. Restore the
  drive and verify recovery. If that test cannot be run, record the gap.

```powershell
# Installer or Upgrade
.\Test-GeoSorter.ps1 -Case $case -Phase CheckApp
# Zip only, with the actual extracted application directory
.\Test-GeoSorter.ps1 -Case Zip -Phase CheckApp -AppDir C:\QA\extracted\GeoSorter
```

CheckApp compares the installed manifest and every FFmpeg runtime file
with the candidate and its source inventory. A different install path
requires the corresponding `-AppDir`.

## Exercise setup, media and retention

1. Cancel both native folder pickers and check that no settings change. Try
   an approved disposable mapped folder in the picker and cancel. Choose
   the two Unicode folders for this case. Verify overlapping folders are
   rejected. Save the separate folders and select **Download & prepare
   place data**. Confirm all three media tools are ready. Check the five
   inbox files remain in place until you explicitly approve the import.
2. Select **Review inbox** and import once. Expect two videos with paired
   GPS sidecars near Boulder, Colorado, and one JPEG with no GPS in
   `_no-gps`. Run CheckImport below. It checks all five original hashes
   and ignores generated playback proxies.
3. Play both six-second clips in Chrome. The H.264 clip has a tone and
   the HEVC clip is silent. Verify the HEVC proxy, seek in both directions,
   toggle fullscreen and check tracks. Favorite a clip and add a marker
   at about two seconds. Record those values. Close Chrome, reopen from
   the tray, then launch the app a second time. Expect one active instance.
4. Disconnect the guest from the network while keeping loopback available.
   Reload and browse the file list, play and seek even if map tiles fail.
   Reconnect. Try the Settings and tray quit controls on separate launches.
   Confirm clean exit after closing a playing tab. Check the favorite and
   marker after reopening. For installer cases, run Setup again with the
   app open, including during a job. Expect refusal, no forced exit and
   intact media when the job finishes. Cancel Setup.
5. For installed copies, verify uninstall refuses while the app runs.
   Quit normally. Uninstall, run CheckUninstalled and reinstall the same
   candidate. Run CheckApp and CheckImport. Confirm configuration,
   annotations, place data and playback persist. For Zip, quit and reopen
   the extracted copy and verify the same data.
6. Finally, choose **Undo** for the import. Run CheckUndo. Confirm the five
   files returned to their original names with identical contents. Quit.

```powershell
# Run each at its corresponding checkpoint.
.\Test-GeoSorter.ps1 -Case $case -Phase CheckImport
.\Test-GeoSorter.ps1 -Case $case -Phase CheckUninstalled  # installed copies only
.\Test-GeoSorter.ps1 -Case $case -Phase CheckUndo
```

## Return the record

Copy `candidate\acceptance-template.json` outside the kit. Preserve every
candidate hash. For each completed scenario record the reviewer, date,
Windows build, account type, Chrome version, VM snapshot, actions and results.
Keep sanitized evidence and note any unexpected prompts or failures. Avoid
including personal paths, GPS data from other media, session URLs or cookies.
Mark a check `PASS` only when verified on that exact clean candidate. Leave
unrun checks pending and record failures with reproduction steps. The
corresponding-source row requires separate review of the actual binaries,
source, build scripts and notices. Return the record to the release owner.
Do not publish this kit or edit the original template.
