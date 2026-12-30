# Windows first-run preview

## User workflow

Install the Windows x64 preview or extract the entire ZIP, then open GeoSorter.
Choose an incoming media folder and a separate empty organized destination. Create
a new destination explicitly if needed. Prepare city data, then select Review
inbox. GeoSorter does not import or move media during setup.

Existing installations can select their original GeoSorter configuration and
catalog. A populated media folder without a catalog cannot be adopted. Missing
drives and missing catalogs require recovery, never silent catalog replacement.

Settings & Help lets users change their inbox while idle, add optional tools,
prepare detailed place data, retry readiness checks, and export allowlisted
diagnostics without secrets or media. Library relocation is not implemented.

The app stays running when the browser closes. Quit waits for active jobs; no
media operation is forcibly terminated. Relaunching opens the existing instance.
Application updates are installed manually from the releases page.

### Media protection in the 0.2.3 source candidate

This candidate upgrades the catalog from version 7 to 8. Keep the old catalog
backup and configuration together. If reverting to 0.2.2, restore that backup
with both versions closed. Review any media changes made since the backup first.
See [import recovery](../README.md#recovering-an-interrupted-import) and the
[local validation record](windows-preview-validation-0.2.3.md) for the behavior,
test coverage and remaining release checks.

### Detailed-place installation status in 0.2.2

Extras now shows **Detailed places are installed and ready to use** and a disabled
**Installed** button when parks, peaks and lakes exist in the active place database.
This also recognizes data prepared with older previews, survives restart and other
Extras jobs, and does not require another download after updating. Repeated setup
requests return without starting another job or rebuilding library resources.

An empty detailed-place source is reported as a failed installation and remains
retryable; a failed refresh leaves previously installed data and its status intact.
City-only refreshes preserve existing detailed places. CLI bootstrap remains
available for deliberate data refreshes.

Validation: 736 backend tests passed (4 skipped), 361 frontend tests passed, lint
and production build passed with existing warnings. Browser checks verified the
completion transition, disabled repeat action, and persistence after refresh;
desktop and narrow layouts were visually inspected with synthetic place fixtures.

### Video repair certificate error in 0.2.0

If Extras reports `CERTIFICATE_VERIFY_FAILED: unable to get local issuer
certificate`, install preview 0.2.1 or later, reopen GeoSorter, and retry Video
repair setup. Quit GeoSorter through the interface or tray before installing the
update. Your existing configuration and library are preserved.

The corrected downloader explicitly loads the bundled certifi CA certificates
alongside Windows/custom trust roots for both the release lookup and ZIP download.
Certificate-chain and hostname verification remain enabled. The packaged smoke
check verifies that this CA bundle can be loaded. Tests cover an empty native
root store and rejection of untrusted certificates; a live GitHub release download
and executable check also passed using the bundled roots alone.

If the error persists in 0.2.1, check Windows date/time and whether a company proxy
or security product requires its approved root certificate in the Windows trust
store. Do not turn off certificate verification to work around the error.

## Developer commands

Prepare the media tools first. From the repository root on Linux x86-64 with
Python 3.10+ and a local Docker engine, run the source builder below. It needs
an empty output directory. The [recipe](../packaging/ffmpeg/README.md)
documents the offline rebuild and [review](ffmpeg-redistribution.md) records
the expected hashes. The Windows workflow performs both builds automatically.

```sh
python3 packaging/ffmpeg/build.py
cd output/release-build/ffmpeg
sha256sum -c SHA256SUMS.txt
```

Copy **both** ZIPs unchanged to `output/release-build/ffmpeg/` in the
Windows checkout. From PowerShell in the repository, a local WSL Ubuntu
installation with Docker can write them there directly with
`wsl.exe -d Ubuntu -- python3 packaging/ffmpeg/build.py`. The builder
rejects a missing or changed archive. Keep the pinned pair together. For
a dependency change, review the entire new recipe and its licenses, rebuild
from the source ZIP and compare before updating the [pins](../packaging/dependencies.json).

On Windows x64 with standard CPython 3.13 and Node.js 24, use a clean
checkout and fresh output folders for a release build.

```powershell
uv sync --locked --group release --python 3.13
uv run --frozen --group release python packaging/build_release.py --prepare-tools-only
$tools = Join-Path $PWD 'output/release-build/tools'
$env:PATH = "$tools/exiftool;$tools/ffmpeg/bin;$env:PATH"
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run build
uv run geosorter desktop
uv run geosorter desktop --config C:\path\to\geosorter.toml
uv run pytest -q
npm --prefix frontend run test
npm --prefix frontend run lint
uv run --group release python packaging/build_release.py
```

Build on Windows x64 with standard CPython 3.13 (Conda-based environments are
rejected because their DLL layout differs). To leave a developer environment intact:

```powershell
$env:UV_PROJECT_ENVIRONMENT = 'output/release-build/venv'
uv sync --group release --python 3.13
uv run --group release python packaging/build_release.py
```

The builder verifies pinned artifact hashes, includes complete
ExifTool support files, freezes the app, tests bundled tools with a restricted PATH,
and generates the ZIP, Inno Setup installer, release manifest, and SHA256SUMS.txt
under `output/releases`. Inno Setup is installed in the build output directory if
not provided through `--iscc`. Build tools are not included in the application.

Unchanged tools are reused only when every file matches the pinned archive. Use a
fresh `output/release-build/tools` directory when changing dependencies; the builder
refuses to combine old and new tool trees. Retain the downloads cache.
Do not copy development configuration, catalogs, or real media into a bundle.

The Windows workflow prepares the pinned ExifTool and FFmpeg distributions before
backend tests, adds their folders to the job's PATH, and checks that each tool
executes. Python dependencies alone do not install these executables. The later
bundle build reuses the same verified files. To prepare them locally without a full
build, run `uv run --group release python packaging/build_release.py --prepare-tools-only`.

Desktop launch uses an explicit configuration, then the saved desktop selection,
then the platform user configuration directory. It ignores shell/cwd config
discovery. Ordinary CLI commands retain their existing precedence. Both installer
and ZIP use the same per-user instance and data. Desktop state, logs, setup job
recovery, and upgrade backups live under the user data directory's `desktop` folder.

## Architecture and access

The desktop-only application wraps the existing library server. It does not
construct that server until configuration, catalog, tools, and city data are ready.
Configuration changes rebuild library resources only when all workers are idle.
Setup jobs are separate from the library JobManager and persist their phase.
GeoNames is indexed and validated in a staging database before replacement.

The launcher binds loopback, reserves its listening socket, uses a Windows mutex,
and authenticates instance activation. A launch URL fragment is exchanged for an
HttpOnly same-site session cookie and removed before mounting the library UI.
Host and Origin checks protect `/api/desktop` and the wrapped library APIs.
Administrator passwords still gate settings and media management. Ordinary
`geosorter serve` does not expose native dialogs, configuration writes, or shutdown.

Before an upgrade migration, the desktop creates a consistent catalog backup and
copies configuration. Newer schemas are refused. Startup failures retain the old
catalog; restoration is manual using the saved backup after closing GeoSorter.

## Release acceptance record

Each review applies to the exact installer,
ZIP, manifest, FFmpeg build information and upstream source archives in a
single build. A rebuild requires a new review. See the [current FFmpeg
review and test results](ffmpeg-redistribution.md), the [earlier 0.2.3
rehearsal](windows-preview-validation-0.2.3.md) and the [historical 0.2.0
record](windows-preview-validation.md). Earlier results do not certify a new build.

### Public pre-release 0.2.4

This single pre-release combines the signed Windows files and the Linux
archive from commit [691dce5](https://github.com/hmallen/geosorter/commit/691dce5d52fae58aaa9316ccb444944432da3eb0).
The maintainer authorized disclosure of seven **UNTESTED** scenarios because
no clean Windows 11 snapshot was available. See [release notes](../packaging/RELEASE_NOTES.md)
for the full list. The regular distribution check still requires every row
to pass. The promotion tool recognizes this exception only for the exact tag,
revision, Windows checksum digest and Linux archive digest. It checks the
matching source review, verifies both signatures and requires an unpublished
prerelease with the testing disclosure before tag verification. A rebuilt
candidate or different version receives no exception.

### Pin a signed candidate

Version 0.2.4 starts a new review. After downloading and verifying the signed
candidate, keep the eight unmodified files in a private `candidate/` directory.
Keep a working copy of `acceptance-template.json` outside that directory as
`acceptance.json`. Record the full commit of the signing run and the SHA-256
of the signed `SHA256SUMS.txt` in `.github/windows-candidates/v0.2.4.json`.
Use the keys `build_commit` and `checksums_sha256`. For a combined release,
also pin `linux_sha256` to the native archive digest. Keep the matching Linux
archive and checksum in `$linux`, separate from the Windows files. Verify the
Linux manifest names the same version and build commit. Commit the pin in a
separate PR based on the signed revision. Never reuse an earlier pin or
generate a pin from an unsigned practice kit.

The [0.2.3 pin](../.github/windows-candidates/v0.2.3.json) is historical.
Keep its original files and evidence together. Only that version had a
reviewed development lockfile exception. Its review cannot cover 0.2.4.

From the checkout with the new pin, set `$qa` to the private review
directory. The first check verifies the eight signed files. The second
requires a completed record for those same files.

```powershell
$record = "$qa/acceptance.json"
uv run --frozen python packaging/promote_candidate.py check v0.2.4 "$qa/candidate"
uv run --frozen python packaging/promote_candidate.py check v0.2.4 "$qa/candidate" --evidence $record --linux-dir $linux
```

### Stage the accepted files before tagging

Only after acceptance and authorization to create a draft, use a clean,
pushed checkout containing the [verification workflow](../.github/workflows/windows-release.yml).
Record its full `git rev-parse HEAD` as the intended tag target. The signed
build must be its ancestor. The verifier rejects changes to application and
build inputs except for the promotion tools and release notes.

With GitHub CLI authenticated for `hmallen/geosorter`, the maintainer can
then run this **local draft creation** command once.

```powershell
uv run --frozen python packaging/promote_candidate.py stage v0.2.4 "$qa/candidate" --evidence $record --linux-dir $linux
```

Staging refuses an existing tag or release. It checks a private copy of
the eight Windows files, the two pinned Linux files and the review record. It uploads the ten assets to an unpublished
prerelease draft and downloads them again for comparison. Keep the acceptance
comment in the draft notes intact. It records both commits, the checksum pin,
the tag, and a decision and digest for each check. Reviewer names and evidence
stay local. If an upload or check fails, stop and inspect the draft. The
tool never overwrites assets or deletes a partial draft.

When authorized to tag, use that same target commit. On a `v*` tag the Windows
workflow verifies the existing files. The separate Linux tag build is a fresh
test run. Keep the pinned archive from the same commit as the signed app.
The Windows verifier downloads the existing draft, checks its target and receipt,
and independently verifies the asset hashes, sources, manifest and signatures.
It uses [GitHub's release list](https://docs.github.com/en/rest/releases/releases#list-releases)
with push access to see drafts. All release API calls on a tag are reads.
The workflow cannot substitute a new build and has no publication step.

Before any separate publication decision, check out the tag and compare the
current draft with the private evidence again. The tag job sees only the
maintainer's receipt. Run these commands from the same checkout with the
local record, using a fresh download folder.

```powershell
$download = Join-Path $env:TEMP ("geosorter-draft-" + [guid]::NewGuid())
uv run --frozen python packaging/promote_candidate.py download v0.2.4 $download
uv run --frozen python packaging/promote_candidate.py verify-tag v0.2.4 $download --evidence $record
```

Stop on any discrepancy. A different build needs a new pin and review.

### Build and test a new candidate

Start with a clean checkout. Use a fresh `output/releases` folder for a new
version and retain older packages separately. The builder generates
`acceptance-template.json` alongside `SHA256SUMS.txt`. Verify the candidate with

```powershell
$revision = git rev-parse HEAD
uv run --frozen python packaging/release_evidence.py output/releases --candidate-only --commit $revision
```

The Windows workflow also runs the following check against a trusted checkout of
[GeoSorter v0.2.2](https://github.com/hmallen/geosorter/commit/a081c930a16f0898f5b357d5c86658baefe3077b).
For a local run set `$previous` to that checkout's root. The script uses the old
source to create a disposable catalog, then launches the extracted ZIP twice
with only Windows System32 on the app's PATH. It checks the backup, annotation
retention, import, tracks, H.264 and HEVC requests, byte ranges, quitting after
canceled video requests, reopening and undo.

```powershell
$tools = Join-Path $PWD 'output/release-build/tools'
$env:PATH = "$tools/exiftool;$tools/ffmpeg/bin;$env:PATH"
uv run --frozen python packaging/check_windows_bundle.py output/releases --previous $previous
```

### Run Windows CI and internal QA

Every pull request to `main` runs Linux tests, the Docker Compose smoke test
and the two Windows checks. Keep `Build and test Linux x86-64`,
`Test Docker Compose`, `Windows CI` and GitGuardian required on `main`.
Windows CI fails if either media verification or package testing fails or
is skipped. PRs check the Windows installer, portable app and kit on the
runner. Only the pinned FFmpeg pair is uploaded for the Windows job, for
one day. Changes to the recipe, installer script, dependency pins or license
invalidate the cache. A cold run rebuilds both archives from the source ZIP
and compares them before caching. A main push that changes these inputs
warms the default branch cache. The optional `media_run_id` selects the
same two pinned archives from a previous run.

For internal testing dispatch `windows-preview.yml` on protected `main`.
With signing unchecked, the workflow uses the public certificate in
`WINDOWS_QA_RECIPIENT` to encrypt the complete unsigned QA kit. Download
`GeoSorter-qa-encrypted` within one day. On the computer that holds the
matching private transfer key, use a fresh output directory and the
recipient ID from setup. Compare the resulting ZIP hash with the build log.

```powershell
gh run download $runId -n GeoSorter-qa-encrypted -D output/release-build
./packaging/Candidate-Transfer.ps1 -RecipientId $recipientId -EncryptedFile output/release-build/GeoSorter-qa.cms -OutputZip output/release-build/qa.zip
Get-FileHash output/release-build/qa.zip
```

### Sign the candidate for internal testing

Dispatch on protected `main` with `sign=true`. The build job seals the tested
files for the isolated signer using the repository secret `WINDOWS_HANDOFF_KEY`
(32 random bytes encoded as 64 hex characters). Rotate it only between runs.
The one-day encrypted handoff is bound to the run ID and commit. Check the
exact commit and successful tests before approving the `windows-signing`
environment as `hmallen`. Limit its deployment policy to `main`. Neither
manual mode creates a release or tag. A tag never starts signing.

The Microsoft Entra application also used for TipTune has a dedicated
federated credential for `repo:hmallen/geosorter:environment:windows-signing`,
issuer `https://token.actions.githubusercontent.com` and audience
`api://AzureADTokenExchange`. Keep the client and tenant IDs, signing endpoint,
account and profile names, and exact certificate subject in the environment
variables referenced by the workflow. Only the signing job requests OIDC.
It signs GeoSorter.exe, compiles Setup from that folder and signs Setup.
Both files must pass Authenticode, publisher and timestamp verification.
The bundled third-party tools retain their original bytes.

The signed files leave the runner only in an encrypted one-day artifact.
The Windows maintainer uses PowerShell 7.4+ and Git for Windows with OpenSSL 3.
For first setup or rotation only, run `$recipient = ./packaging/Candidate-Transfer.ps1 -NewRecipient`.
Set the environment variable `WINDOWS_KIT_RECIPIENT` and the repository
variable `WINDOWS_QA_RECIPIENT` in GitHub to `$recipient.PublicCertificate`.
Retain `$recipient.RecipientId` locally.
Only the creating Windows user can unlock the transfer key stored under
`%LOCALAPPDATA%\GeoSorterBuild`. This key is separate from Azure signing.

In a clean checkout at the approved revision, with a fresh output directory,
use the signed run ID and the recipient ID from setup. Check the hashes against
the signing log and run the packaged desktop checks above on the signed assets.

```powershell
gh run download $runId -n GeoSorter-signed-encrypted -D output/release-build
./packaging/Candidate-Transfer.ps1 -RecipientId $recipientId -EncryptedFile output/release-build/GeoSorter-signed.cms -OutputZip output/release-build/signed.zip
Expand-Archive output/release-build/signed.zip output/releases
$revision = git rev-parse HEAD
uv run --frozen python packaging/release_evidence.py output/releases --candidate-only --commit $revision
```

### Prepare Windows 11 acceptance

For a signed candidate, use the decrypted signed files and the pinned
tools prepared earlier. To create the kit locally, use

```powershell
uv run --frozen python packaging/make_windows_test_kit.py output/releases --commit $revision
```

Keep the ZIP in `output/desktop-qa/` with its `.zip.sha256` file. It contains
the exact candidate, helper script, [test instructions](../packaging/windows-test-kit/README.md)
and five disposable files. Restore a fresh Windows 11 snapshot before each
installer, ZIP and upgrade test. A separately held baseline is required for
the upgrade. The kit excludes the old release. For an internal practice run
from a modified tree, omit `--commit`. Such kits are labeled `rehearsal` and
cannot support distribution approval.

### Review before sharing

Copy `acceptance-template.json` outside the candidate folder. For each row below,
record `status` as `PASS` only after the check succeeds. Fill in `reviewer`
and `evidence` with the tester and a result or a reference to retained evidence.
Keep the shipped manifest and blank template unchanged.

| Scenario | Required evidence for the exact builds |
| --- | --- |
| Clean Windows 11 standard user | Without Python, Node, ExifTool or FFmpeg installed, install, set up, import, play, quit and reopen. |
| ZIP on clean Windows 11 | Extract the entire ZIP and repeat the same workflow, checking data retention. |
| Existing-version upgrade | Preserve configuration, media, catalog, favorites and markers. Check backup and migration failure handling. |
| Installer with app running | Confirm installation refuses binary replacement and active work finishes. |
| Uninstall and reinstall | Confirm the user data and library are unchanged. |
| Native dialogs and tray | Test cancellation, Unicode paths, mapped drives, relaunch and quit. |
| Playback | Check H.264, CPU-only HEVC proxy, seeking, fullscreen and offline browsing in the browser. |
| Corresponding source | Review matching upstream source, linked libraries, patches, build scripts and notices against the actual binary archive. |

Review the [FFmpeg evidence](ffmpeg-redistribution.md) against the exact
candidate. The [verifier](../packaging/release_evidence.py) checks the
source archive, dependency inventory, scripts, configure flags and every
bundled FFmpeg file. It also checks the separate ExifTool source archive.
Retain a rebuild log and compare both ZIPs to the reviewed digests. Verify
the installer contents after installation with the Windows kit. Leave every
unverified row pending. Run the final check against the clean reviewed commit
with the completed copy of the acceptance record.

```powershell
uv run --frozen python packaging/release_evidence.py output/releases --commit $revision --evidence review/acceptance.json
```

An optional `--materials` argument cross-checks an additional copy of the
included FFmpeg source ZIP. These commands validate evidence locally. They
do not publish anything or decide legal compliance. Before authorizing a
release, confirm that the draft includes both matching source archives,
clear download directions, the notices and the checksums. Keep the source
available alongside distributed packages at no additional charge and
verify the downloads as a recipient. Check both signatures again on the
exact files chosen for distribution.
